# AetherEM

AetherEM 以 openEMS 的 EC-FDTD 求解器複核印刷天線幾何，輸出複數 S 矩陣、50 Ω 參考下的反射與阻抗、NF2FF 遠場和代理模型誤差。輸入支援 YAML、JSON 及批次 CSV。每個案例使用獨立目錄保存求解器輸入和輸出。

**直接在 GitHub 執行**　開啟工作流程，點選 **Run workflow**，選擇 `smoke` 後執行。完成後可在該次執行頁面下載 **AetherEM-results**。[開啟 GitHub 模擬](https://github.com/zone1059123/AetherEM/actions/workflows/simulate.yml)

第一次操作可從小型案例開始，再匯入自己的天線尺寸、批次 CSV 或代理模型。[中文使用說明](docs/使用說明.md)

## 安裝

### Codex Cloud

在此 Debian 13 x86-64 環境執行下列指令。安裝腳本透過 APT 驗證套件，將原生依賴解包到工作區，再從固定的 openEMS 0.37 原始碼編譯 Python 綁定。

```bash
cd /workspace/AetherEM
bash scripts/setup-cloud.sh
source /workspace/.aetherem-build/activate.sh
python -m aetherem --config examples/smoke.yaml --output runs/cloud-check
```

依預設網格與頻寬，常規案例可能需要數分鐘以上。Smoke 案例使用小型高頻貼片，適合快速驗證原生求解、NF2FF 和 ParaView 匯出。

### Linux 與 Google Colab

使用 Debian 或 Ubuntu。如果系統套件庫提供相容的 **openEMS 0.37 或更新版本**及兩套 Python 綁定，可先使用套件安裝。某些套件庫只含較舊的 openEMS，或將 CSXCAD Python 綁定包在 `python3-openems` 內。使用系統 Python 建立可讀取系統套件的 venv，再做功能驗證。

```bash
sudo apt-get update
apt-cache policy openems python3-openems python3-csxcad
sudo apt-get install -y openems python3-openems python3-venv
# 如該發行版將綁定拆開且提供 python3-csxcad，也安裝該套件。
/usr/bin/python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -c 'from CSXCAD import ContinuousStructure; from openEMS import openEMS; from openEMS.utilities import HDF5Dump; print(openEMS(), ContinuousStructure())'
```

缺少套件、版本偏舊或上一步無法匯入時，使用官方原始碼。先從 AetherEM 根目錄執行以下 Bash 指令。Colab 可放在 `%%bash` 儲存格，在每個需執行驗證的儲存格重新啟用 venv，並先 `cd` 到 AetherEM 的位置。在 Colab 掛載持久儲存區前，單次 runtime 的編譯結果與輸出會隨 runtime 回收而消失。

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  build-essential git cmake pkg-config python3-dev python3-venv \
  libhdf5-dev libtinyxml-dev libboost-all-dev libcgal-dev libvtk9-dev
project_dir="$PWD"
prefix="$HOME/opt/openEMS-0.37"
git clone --branch v0.37.0 --recurse-submodules \
  https://github.com/thliebig/openEMS-Project.git "$HOME/src/openEMS-0.37"
cd "$HOME/src/openEMS-0.37"
./update_openEMS.sh "$prefix" --disable-GUI --python --njobs=4
source "$prefix/venv/bin/activate"
export LD_LIBRARY_PATH="$prefix/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
cd "$project_dir"
python -m pip install -r requirements.txt
python -c 'from CSXCAD import ContinuousStructure; from openEMS import openEMS; from openEMS.utilities import HDF5Dump; print(openEMS(), ContinuousStructure())'
python -m aetherem --config examples/smoke.yaml --output runs/linux-check
```

### Windows x64

下載官方 release ZIP，確認其中的 openEMS 和 CSXCAD wheels 對應相同的 Python ABI。下例用 CPython 3.12。`cp313` wheel 則搭配 `py -3.13`。將 ZIP 解壓到 `C:\openEMS`，再從 AetherEM 根目錄執行 PowerShell。`CSXCAD_INSTALL_PATH` 指向 DLL 所在目錄。[官方 Windows 預編譯包](https://github.com/thliebig/openEMS-Project/releases)

```powershell
Get-ChildItem C:\openEMS\python\*.whl
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
$env:CSXCAD_INSTALL_PATH = "C:\openEMS"
$env:OPENEMS_INSTALL_PATH = "C:\openEMS"
$env:Path = "C:\openEMS;" + $env:Path
& $python -m pip install -r requirements.txt
& $python -m pip install --no-index --find-links C:\openEMS\python CSXCAD openEMS
& $python -c "from CSXCAD import ContinuousStructure; from openEMS import openEMS; from openEMS.utilities import HDF5Dump; print(openEMS(), ContinuousStructure())"
& $python -m aetherem --config examples/smoke.yaml --output runs/windows-check
```

在新 PowerShell 工作階段需重新設定路徑。若要保留 CSXCAD 安裝目錄，可執行 `setx CSXCAD_INSTALL_PATH "C:\openEMS"`，再開新工作階段。

## 執行

每次選擇新的或空的輸出目錄。批次按輸入順序執行。一個案例失敗後會記錄原因並繼續。單筆例外會標記為 `skipped` 並繼續，時間步上限仍會觸發非零結束狀態。達到上限的案例仍會保留可供診斷的資料。

```bash
# 預設 FR4 開槽貼片、S11、遠場、合成資料代理模型對比
python -m aetherem --output runs/default

# 以最佳化報告覆寫幾何
python -m aetherem --cases examples/optimization_report.json --output runs/report

# 順序驗證 CSV 中的兩組幾何
python -m aetherem --cases examples/cst_verification_queue.csv --output runs/batch

# 建立兩次獨立激勵，輸出 S11/S21/S12/S22
python -m aetherem --config examples/mimo.yaml --output runs/mimo

# 先檢查網格、材料和兩次激勵的求解器初始化
python -m aetherem --config examples/mimo.yaml --setup-only --output runs/mimo-setup
```

- JSON 報告可用 `geometry`、`parameters` 或 `best_params` 包含幾何，或直接在根層提供幾何鍵。多案例可用 JSON 陣列，或使用 `{"cases": [...]}`。CSV 的欄位為幾何鍵，可附 `case_id`、`topology`、`material`。多邊形與端口陣列請使用 JSON 或 YAML。
- `patch_height_mm` 代表銅箔厚度。預設含同厚度的底面接地與頂面有限導電率銅箔。十參數策略將兩道狹槽配置於饋線兩側，`length_imp_line_mm` 從饋線底部量到內嵌接點，`width_slot_mm` 為每側狹槽寬度。
- `multiband_mimo` 使用平面座標 `polygons_mm` 定義導體，`ports` 提供 `x`、`y`、`width`、`impedance`。多邊形使用不自交的外輪廓，可用相接多邊形定義枝節。附帶案例示範 2.4、5、6 GHz 的分析頻窗，實際共振由幾何決定。
- 自訂策略可繼承 `BaseAntennaTopology`，提供 `board_bounds()` 和 `ports`，實作 `build_geometry(CSX, mesh_hints)`、`setup_ports(FDTD, CSX)`、`get_critical_edges()`，並在同一個 Python 程序中先呼叫 `register_topology()` 再使用 CLI 或 `BatchVerificationRunner`。現有介面使用 mm、平面電路與笛卡兒網格。

### 材料和求解設定

`material` 接受 `FR4`、`RO4003C`，或 `{epsilon_r: 3.2, loss_tangent: 0.004}`。介質損耗等效導電率以掃頻中心 $f_0$ 計算並在一次寬頻模擬內固定，因此損耗近似在 $f_0$ 對齊提供的 `loss_tangent`。銅箔使用 openEMS conducting sheet 與 5.8×10⁷ S/m。有限導電率、銅厚與介質損耗會影響功率結果。材料色散、銅粗糙度和測試治具可透過專案策略另行建模。

網格以最高頻率控制解析度，關鍵邊緣的相鄰網格不超過設定的 0.15–0.25 mm 或 `λg/40` 中較小值。基板 Z 軸至少六層。空氣緩衝依掃頻最低頻率的 `λ₀/4` 計算，PML 另外占八層。每軸實際最大相鄰比例記錄在 `mesh.json`，openEMS 預設使用 Rennigs 方法計算穩定時間步。可用 `simulation.timestep_method: cfl` 切換為 CFL。預設 Gaussian 激勵為 1.5–3.5 GHz，最多 150,000 步，殘餘能量門檻 10⁻⁵。高 Q 設計可提高時間步上限、縮小網格並重算，以確認結果對數值設定的敏感度。

`postprocess.resonance_bands_ghz` 可指定各頻窗，例如 `[[2.3, 2.6], [5.0, 5.8]]`。未指定時取掃頻內的最低反射點。當最低點位於掃頻端點時，`summary.json` 會標記。遠場會以同一激勵重跑，僅記錄最低點附近選定頻率的表面資料，以降低寬頻時域資料量。兩埠的輻射效率分母是所有埠的淨接受功率，實現增益分母是激勵埠入射功率。報告中的瓦特值以 1 W 入射功率正規化。XZ 與 YZ 是固定幾何切面，對非對稱天線應依極化方向解讀。

### 接入研究用代理模型

```bash
python -m aetherem --cases optimization_report.json \
  --registry model_registry.json --trust-models --output runs/research
```

`examples/model_registry.json` 示範一個 pointwise 的 joblib 模型。每項均提供模型名稱、相對於 registry 的路徑、特徵鍵與順序、頻率單位和輸出格式。模型應包含訓練時使用的前處理，例如保存成 scikit-learn Pipeline。對有命名欄位的模型，可保存一個接受同樣特徵順序陣列的封裝。

| 設定 | 值或用途 |
| --- | --- |
| `backend` | `joblib` 或 `torchscript` |
| `mode` | `pointwise` 每列一個頻率，`curve` 每列一組幾何並輸出整條曲線 |
| `features` | 模型訓練特徵的幾何鍵順序 |
| `input_frequency_unit` | `GHz`、`MHz` 或 `Hz`，用於 `pointwise` |
| `frequency_feature_index` | 頻率欄位的零起始位置，預設附在幾何特徵之後 |
| `output_unit` | `db` 或反射係數 `linear` |
| `output_frequencies_ghz` | `curve` 原生頻率網格，必須覆蓋模擬頻帶，程式在網格內插值 |

外部模型由 `joblib.load` 或 TorchScript 反序列化，僅對可信來源使用 `--trust-models`。若 registry 模型依賴 XGBoost、PyTorch 或特定 scikit-learn 版本，請在同一 venv 安裝訓練時所用版本。預設範例的回歸器由合成資料訓練，可直接產生對比圖。研究上的誤差以實際模型與驗證案例計算。

### 結果

| 檔案 | 資料 |
| --- | --- |
| `em_comparison_summary.json` | 有效樣本與配對筆數、達標率、規格一致率、MAE、Bias 及反射功率誤差 |
| `em_validation_summary.csv` | 目標頻率的 CST、ML 與 openEMS 逐案比較、案例狀態、S11 谷底、−10 dB 頻寬、首個 NF2FF 結果與代理模型誤差 |
| `circuit.csv` | 複數 S 矩陣及 dB、VSWR、阻抗實部及虛部，每列一個頻點 |
| `s11.png`、`s11_comparison.csv` | S11 曲線、規格線、谷底標註及逐頻點模型數值 |
| `summary.json` | 最低點、匹配頻帶及其是否被掃頻邊界截斷、遠場與模型指標 |
| `*_polar.png`、`*_far_field_3d.png`、`*_far_field.npz` | XZ/YZ 極座標切面、3D 實現增益圖與完整複數遠場角度網格 |
| `*.vtr` | ParaView 直角網格，座標為 m，E 場為 V/m，面電流為 A/m |

模型誤差以「預測減模擬」輸出，RMSE 使用相同頻率網格。`−10 dB` 頻寬對每段連續區間做門檻內插，百分比以該區間中心頻率計算。CSV/JSON 的共振頻率使用掃頻取樣點。

電場／電流監視器可加入下列設定。頻域 VTR 分別保存實部和虛部。面電流由導體上、下兩側最近網格平面的切向磁場跳變 $\hat{z}\times(H_\mathrm{above}-H_\mathrm{below})$ 估算。時域模式會保留原始 HDF5，`time_export_stride` 可降低轉出的 VTR 數量。

```yaml
postprocess:
  far_field: true
  fields:
    frequency: true
    frequency_ghz: [2.45]
    time: false
    time_export_stride: 20
```

### Blind #01 單因子驗證

在 GitHub Actions 選擇 `default`，將 `cases_file` 設為 `cases_blind01.json`，留空 `cases_json`。此檔只含 Case 1001（Lp 29.3 mm）。固定損耗正切 0.02、導電率 58000000 S/m。介電常數與損耗正切留白時沿用原材料。

| 組別 | epsilon_r | metal_model | copper_thickness_mm | mesh_ratio |
|---|---:|---|---:|---:|
| P0（可沿用相同設定的舊結果） | 4.4 | 2d_sheet | 0 | 1 |
| P1 | 4.3 | 2d_sheet | 0 | 1 |
| P2 | 4.4 | 3d_solid | 0.035 | 1 |
| P3 | 4.4 | 2d_sheet | 0 | 1.25 |

本機可用欄位大寫加上 `EM_` 前綴覆蓋參數。例如

```bash
EM_EPSILON_R=4.3 python -m aetherem --config examples/default.yaml --cases cases_blind01.json --output runs/blind-p1
```

薄片幾何厚度為零，損耗沿用 patch_height_mm。只比較 S 參數時可選 default_sparams（本機加 --no-far-field），省去第二次遠場求解。3D 作業時限為 360 分鐘。實體銅由接地面向下、貼片向上延伸，步數上限至少 100 萬，耗時可能超過 Actions 時限。請先檢查收斂與網格，實體銅的網格未解析集膚深度，損耗差異僅供探索。mesh_ratio 會縮小空氣、基板與邊緣的目標網格間距。實際設定見 mesh.json。分別比較 resonance_mhz、s11_min_db 和固定 2.389 GHz 的 openEMS_s11_dB。

### Blind 23（Case 2005）為什麼增加 P4、P5？

原模型把 `length_imp_line_mm` 解讀為從凹槽內端往下量的饋線長度。Case 2005 的基板下緣在 y = −20 mm，凹槽內端在 −6.65 mm。長 3 mm 的饋線從 −9.65 mm 開始，距板邊仍有 10.35 mm。為了檢查材料與饋入方式對 CST 頻差的影響，新增兩個可選模型。保留原預設，避免改變 Stage 6 的訓練與驗收條件。

| 模型 | εr | 貼片與饋線 | 饋線長度 | 端口 y | S11 最低點 | 相對 2383 MHz |
|---|---:|---|---:|---:|---:|---:|
| P0 | 4.4 | 銅薄片 | 3 mm | −9.65 mm | 2341.4 MHz | −41.6 MHz |
| P1 | 4.3 | 銅薄片 | 3 mm | −9.65 mm | 2367.4 MHz | −15.6 MHz |
| P4 | 4.3 | PEC | 3 mm | −9.65 mm | 2367.6 MHz | −15.4 MHz |
| P5 | 4.3 | PEC | 13.35 mm | −20 mm | 2377.3 MHz | −5.7 MHz |

四組都保留銅接地面、損耗正切 0.02 和 50 Ω 集總埠。P4 只改上層導體，最低點移動 +0.2 MHz。P5 依各案例的基板與凹槽位置推算饋線全長，取代輸入的饋線長度。端口跟著移到板邊，網格也重新生成，所以 +9.7 MHz 包含這些變化。原始 CST 饋入方式尚待工程檔確認。單一案例無法解釋整批平均頻差，也無法據此判定求解器誤差。

**重現方式**　GitHub Actions 選 `p4` 或 `p5`，其餘留預設即可執行 [Case 2005](cases_blind23.json) 的 S 參數模擬。也可以指定其他 slotted_patch 案例。兩者都使用 `2d_sheet` 銅接地面及零幾何銅厚。εr 留白採 4.3，明填會覆蓋。實際材料、饋線長度與端口位置記錄在 `mesh.json`。

```bash
python -m aetherem --patch-profile p4 --cases cases_blind23.json --no-far-field --output runs/p4
python -m aetherem --patch-profile p5 --cases cases_blind23.json --no-far-field --output runs/p5
python scripts/patch_minimum.py runs/p4/case_0001 runs/p5/case_0001
```

上表沿用 1.5–3.5 GHz 激發。一般摘要以 5 MHz 間距加目標頻點取樣。上表另對原始時域訊號在 1.8–2.8 GHz 每 0.1 MHz 計算 S11，避免把 P1、P4 落在相鄰取樣點解讀為相差 5 MHz。取樣間距不代表物理精度。
