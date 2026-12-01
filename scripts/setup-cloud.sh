#!/usr/bin/env bash
# Debian 13 x86-64 managed Cloud image. Install entirely under /workspace.
set -euo pipefail
if [[ $(dpkg --print-architecture) != amd64 ]] || ! rg -q '^VERSION_CODENAME=trixie$' /etc/os-release; then
    echo "Use the Linux instructions in README.md for this platform." >&2
    exit 1
fi

build=/workspace/.aetherem-build
prefix=/workspace/.aetherem-native
packages=/workspace/.aetherem-apt
root=$packages/root
sources=/workspace/.aetherem-openems-src
venv=/workspace/.aetherem-venv
mkdir -p "$build"

cat > "$build/activate.sh" <<'ACTIVATE'
#!/usr/bin/env bash
source /workspace/.aetherem-venv/bin/activate
export LD_LIBRARY_PATH="/workspace/.aetherem-native/lib:/workspace/.aetherem-apt/root/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export MPLCONFIGDIR=/workspace/.aetherem-build/matplotlib
export XDG_CACHE_HOME=/workspace/.aetherem-build/cache
mkdir -p "$MPLCONFIGDIR" "$XDG_CACHE_HOME"
ACTIVATE

if [[ -x "$venv/bin/python" ]]; then
    source "$build/activate.sh"
    if python -c 'import CSXCAD, openEMS, openEMS.utilities, numpy, scipy, matplotlib, sklearn, yaml, joblib, h5py'; then
        python -m pip check
        exit 0
    fi
else
    python -m venv "$venv"
    source "$build/activate.sh"
fi
python -m pip --no-cache-dir install numpy==2.5.5 scipy==1.18.1 matplotlib==3.11.2 \
    h5py==3.16.0 PyYAML==6.0.4 joblib==1.6.0 scikit-learn==1.9.1 \
    Cython==3.3.2 cmake==3.31.10

mkdir -p "$packages"/{lists/partial,cache/archives/partial,root,etc.d}
printf 'deb https://deb.debian.org/debian trixie main\n' > "$packages/sources.list"
cat > "$packages/apt.conf" <<'APT'
Dir::Etc::sourcelist "/workspace/.aetherem-apt/sources.list";
Dir::Etc::sourceparts "/workspace/.aetherem-apt/etc.d";
Dir::Etc::parts "/workspace/.aetherem-apt/etc.d";
Dir::State::lists "/workspace/.aetherem-apt/lists";
Dir::Cache "/workspace/.aetherem-apt/cache";
Acquire::Languages "none";
APT
export APT_CONFIG="$packages/apt.conf"
apt-get update
# Read signed APT metadata and fetch verified packages into this user's cache.
# APT never installs packages or takes the host dpkg lock in this mode.
apt-get -o Debug::NoLocking=true -y --download-only --no-install-recommends install \
    libvtk9-dev libhdf5-dev libtinyxml-dev libcgal-dev libboost-thread-dev \
    libboost-date-time-dev libboost-serialization-dev libboost-chrono-dev \
    libboost-program-options-dev libboost-system-dev
for deb in "$packages"/cache/archives/*.deb; do
    dpkg-deb -x "$deb" "$root"
done
# APT didn't download runtime libraries already present in the host image.
# Make those specific host files available to relocated CMake package targets.
for library in /usr/lib/x86_64-linux-gnu/*.so*; do
    if [[ ! -e "$root$library" && ! -L "$root$library" ]]; then
        ln -s "$library" "$root$library"
    fi
done

commit=974294ba7d812ef5a46a4760593057aee7ce6866
if [[ ! -d "$sources/.git" ]]; then
    git clone --depth 1 --branch v0.37.0 --recurse-submodules --shallow-submodules \
        https://github.com/thliebig/openEMS-Project.git "$sources"
fi
if [[ $(git -C "$sources" rev-parse HEAD) != "$commit" ]]; then
    echo "Unexpected openEMS source revision at $sources" >&2
    exit 1
fi
git -C "$sources" submodule update --init --recursive

export CC=gcc CXX=g++
export CMAKE_PREFIX_PATH="$prefix:$root/usr"
export PKG_CONFIG_PATH="$root/usr/lib/x86_64-linux-gnu/pkgconfig"
export PKG_CONFIG_SYSROOT_DIR="$root"
export HDF5_ROOT="$root/usr/lib/x86_64-linux-gnu/hdf5/serial"
export CPLUS_INCLUDE_PATH="$root/usr/include:$root/usr/include/x86_64-linux-gnu"
export LIBRARY_PATH="$root/usr/lib/x86_64-linux-gnu"
for component in fparser CSXCAD openEMS; do
    cmake -S "$sources/$component" -B "$build/$component" \
        -DCMAKE_DISABLE_FIND_PACKAGE_MPI=TRUE -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX="$prefix" -DFPARSER_ROOT_DIR="$prefix" -DCSXCAD_ROOT_DIR="$prefix" \
        -DHDF5_hdf5_LIBRARY_RELEASE="$HDF5_ROOT/libhdf5.so" \
        -DHDF5_hdf5_hl_LIBRARY_RELEASE="$HDF5_ROOT/libhdf5_hl.so" \
        -DCMAKE_EXE_LINKER_FLAGS="-Wl,-rpath-link,$root/usr/lib/x86_64-linux-gnu"
    cmake --build "$build/$component" --parallel 4
    cmake --install "$build/$component"
done
cd "$sources"
./scripts/build_python.sh --cpp-install-dir "$prefix" --python-venv-dir "$venv"
python -m pip check
python -c 'from CSXCAD import ContinuousStructure; from openEMS import openEMS; print(openEMS(), ContinuousStructure())'
