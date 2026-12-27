# EPUB to CBZ

將以圖片為主的 EPUB 批次轉換成 CBZ，方便使用漫畫閱讀器開啟。

## 使用方式

### 使用 Windows 執行檔

執行 [dist_release/extract_epub_images.exe](dist_release/extract_epub_images.exe)，再選取一或多個 EPUB，點選「開始批次提取」。

也可以在 Windows 檔案總管中多選 `.epub` 後，使用「開啟方式」選取 `extract_epub_images.exe`。程式會只開啟一個視窗，自動收集所有選取的檔案並開始轉檔。

## 輸出位置

每本 EPUB 都會輸出為同名 `.cbz`，放在原始 EPUB 同層的 `result` 資料夾。

```text
D:\Books\comic01.epub
D:\Books\result\comic01.cbz
```

CBZ 內的圖片會依閱讀順序重新命名為 `0001.jpg`、`0002.jpg` 等格式。

成功建立 CBZ 後，原始 EPUB 會自動移至 Windows 資源回收筒，可由資源回收筒還原。

## 功能

- 支援多本 EPUB 批次轉檔。
- 從 EPUB HTML/XHTML 的 `<img>` 引用取得圖片並保留頁面順序。
- 偵測 EPUB metadata 與檔名中的封面圖片，優先輸出封面。
- 自動略過重複圖片。
- 單一檔案失敗時，其他檔案仍會繼續處理。
- 成功轉檔後，原始 EPUB 會移至 Windows 資源回收筒。
- 顯示處理進度與完成摘要。

## 開發環境

需要 Python 3.12 或相容版本，以及以下套件：

```powershell
pip install ebooklib beautifulsoup4 lxml pyinstaller
```

執行原始碼：

```powershell
python extract_epub_images.py
```

打包 Windows 執行檔：

```powershell
pyinstaller --clean --noconfirm --distpath dist_release --workpath build_release extract_epub_images.spec
```

## 限制

此工具主要支援由 HTML/XHTML `<img>` 標籤引用的 EPUB 圖片。CSS 背景圖、SVG 內嵌資源或其他非標準結構可能不會被擷取。

完整技術規格請參閱 [spec.md](spec.md)。
