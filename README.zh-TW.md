# Whisper Subtitles for DaVinci Resolve（繁體中文版）

用 Whisper 在 DaVinci Resolve 內直接產生字幕，可取代內建的「Create Subtitles from Audio」。
斷行由程式依語意處理，適合直式短影音（每行 18 字內）。全程在本機執行，音訊不會上傳。

> 本專案 fork 自 [rinste/davinci-whisper-subtitles](https://github.com/rinste/davinci-whisper-subtitles)
> （Stefano Rinaldo，MIT 授權），並加入：介面繁體中文化、`繁體中文 (zh-TW)` 語言選項
> （以提示詞引導 Whisper 輸出繁體字）、Windows 安裝修正。原作者授權條款完整保留於 `LICENSE`。

## 需求

- DaVinci Resolve（Free 或 Studio）
- Python 3.9 以上
- ffmpeg（Windows：`winget install Gyan.FFmpeg`）
- 首次執行會下載 Whisper 模型（`large-v3` 約 3 GB）

## 安裝（Windows）

```powershell
git clone https://github.com/qwer2415wy/davinci-whisper-subtitles.git
cd davinci-whisper-subtitles
powershell -ExecutionPolicy Bypass -File install.ps1
```

安裝程式會建立 virtualenv，並把外掛放進 Resolve 的 Scripts 資料夾
（優先建立 symlink，失敗則複製檔案；複製的話每次 `git pull` 後需重跑安裝）。
解除安裝：`powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall`。

macOS 請改用 `./install.sh`。

## 使用方式

1. **重新啟動 DaVinci Resolve**（Scripts 選單只在啟動時載入）。
2. 開啟要加字幕的 timeline。可用 In/Out 標記只處理一段範圍。
3. 選單 **Workspace > Scripts > Whisper Subtitles**。
4. 選擇音訊軌、語言（自動偵測 / 繁體中文 / 英文…）、模型，以及每行字數與行數。
5. 按 **Create**，字幕會出現在 Subtitle 1 軌。若該軌已有字幕，需勾選「取代現有字幕」。

### 選項建議

| 項目 | 建議 |
| --- | --- |
| 中文影片 | 語言選「繁體中文」 |
| 模型 | `large-v3` 最準；`turbo` 較快；沒有 GPU 時可先用 `medium` |
| 直式影片 | 每行 18 字、1 行 |

## 疑難排解

- 選單看不到外掛：確認已重啟 Resolve，並檢查 Scripts 資料夾內有 `Whisper Subtitles.py`。
- 找不到 ffmpeg：安裝後重開終端機與 Resolve，使 PATH 生效。
- 錯誤紀錄：`%USERPROFILE%\whisper_subtitles.log`。

完整功能說明（斷行規則、時間軸處理等）請見英文版 [README.md](README.md)。

## 授權

MIT。原始著作 © 2026 Stefano Rinaldo；本 fork 的修改同以 MIT 釋出。
