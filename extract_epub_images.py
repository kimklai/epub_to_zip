import ctypes
import json
import posixpath
import socket
import sys
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from tkinter import Tk, filedialog, Button, Label, messagebox, ttk
from ctypes import wintypes

from bs4 import BeautifulSoup
from ebooklib import ITEM_DOCUMENT, ITEM_IMAGE, epub


INSTANCE_HOST = "127.0.0.1"
INSTANCE_PORT = 49218
FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


@dataclass
class ExtractionResult:
    epub_path: str
    output_cbz_path: str
    image_count: int
    recycle_error: str | None = None


def normalize_book_path(path: str) -> str:
    normalized = posixpath.normpath(path.replace("\\", "/"))
    if normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def resolve_image_reference(html_file_name: str, src: str) -> str:
    normalized_src = src.strip()
    if not normalized_src or normalized_src.startswith(("http://", "https://", "data:")):
        return ""

    base_dir = posixpath.dirname(normalize_book_path(html_file_name))
    joined = posixpath.join(base_dir, normalized_src)
    return normalize_book_path(joined)


def collect_book_items(book):
    image_by_path = {}
    html_items = []

    for item in book.get_items():
        if item.get_type() == ITEM_IMAGE:
            image_by_path[normalize_book_path(item.file_name)] = item
        elif item.get_type() == ITEM_DOCUMENT:
            html_items.append(item)

    return image_by_path, html_items


def collect_cover_candidates(book, image_by_path):
    candidates = []

    for _, attrs in book.get_metadata("OPF", "cover"):
        cover_id = attrs.get("content")
        if not cover_id:
            continue
        try:
            cover_item = book.get_item_with_id(cover_id)
        except Exception:
            cover_item = None
        if cover_item:
            candidates.append(normalize_book_path(cover_item.file_name))

    for image_path in image_by_path:
        if "cover" in Path(image_path).name.lower():
            candidates.append(image_path)

    ordered = []
    seen = set()
    for candidate in candidates:
        if candidate in image_by_path and candidate not in seen:
            seen.add(candidate)
            ordered.append(candidate)
    return ordered


def build_image_order(html_items, image_by_path, cover_candidates):
    ordered_paths = []
    seen = set()

    for cover_path in cover_candidates:
        if cover_path not in seen:
            seen.add(cover_path)
            ordered_paths.append(cover_path)

    for html in html_items:
        soup = BeautifulSoup(html.get_content(), "lxml")
        for img in soup.find_all("img"):
            src = img.get("src")
            if not src:
                continue
            resolved_path = resolve_image_reference(html.file_name, src)
            if resolved_path and resolved_path in image_by_path and resolved_path not in seen:
                seen.add(resolved_path)
                ordered_paths.append(resolved_path)

    return ordered_paths


def write_cbz(output_cbz_path, ordered_paths, image_by_path):
    output_path = Path(output_cbz_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="epub_to_cbz_") as temp_dir:
        temp_path = Path(temp_dir)

        for index, image_path in enumerate(ordered_paths, start=1):
            image_item = image_by_path[image_path]
            ext = Path(image_path).suffix.lower() or ".img"
            file_name = f"{index:04d}{ext}"
            (temp_path / file_name).write_bytes(image_item.get_content())

        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zipf:
            for file_path in sorted(temp_path.iterdir()):
                zipf.write(file_path, arcname=file_path.name)


def move_to_recycle_bin(file_path):
    """Move a file to the Windows Recycle Bin instead of permanently deleting it."""
    source_path = str(Path(file_path).resolve()) + "\0\0"
    operation = SHFILEOPSTRUCTW(
        wFunc=FO_DELETE,
        pFrom=source_path,
        fFlags=FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI,
    )
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))

    if result != 0:
        raise OSError(result, "無法將 EPUB 移至資源回收筒")
    if operation.fAnyOperationsAborted:
        raise OSError("將 EPUB 移至資源回收筒的操作已取消")


def extract_images_from_epub(epub_path, output_cbz_path):
    print(f"開始處理 EPUB: {epub_path}")
    book = epub.read_epub(epub_path)

    image_by_path, html_items = collect_book_items(book)
    cover_candidates = collect_cover_candidates(book, image_by_path)
    ordered_paths = build_image_order(html_items, image_by_path, cover_candidates)

    if not ordered_paths:
        raise ValueError("找不到可輸出的圖片，這本 EPUB 可能不是以標準 <img> 圖片頁面組成。")

    write_cbz(output_cbz_path, ordered_paths, image_by_path)

    recycle_error = None
    try:
        move_to_recycle_bin(epub_path)
    except OSError as exc:
        recycle_error = str(exc)
        print(f"無法將原始 EPUB 移至資源回收筒: {recycle_error}")

    print(f"總共儲存 {len(ordered_paths)} 張圖片到 CBZ: {output_cbz_path}")
    print("-" * 40)
    return ExtractionResult(
        epub_path=epub_path,
        output_cbz_path=output_cbz_path,
        image_count=len(ordered_paths),
        recycle_error=recycle_error,
    )


def choose_epubs():
    paths = filedialog.askopenfilenames(
        title="選擇 EPUB 檔案（可多選）",
        filetypes=[("EPUB files", "*.epub")],
    )
    if paths:
        epub_paths.clear()
        epub_paths.extend(paths)
        lbl_epub.config(text=f"已選擇 {len(paths)} 本 EPUB")
        lbl_progress.config(text="準備開始")


def get_epubs_from_command_line():
    """Return valid EPUB files supplied by Windows when the app is opened."""
    epub_files = []
    seen = set()

    for argument in sys.argv[1:]:
        path = Path(argument)
        resolved_path = path.resolve()
        if (
            path.suffix.lower() == ".epub"
            and path.is_file()
            and resolved_path not in seen
        ):
            seen.add(resolved_path)
            epub_files.append(str(resolved_path))

    return epub_files


def create_primary_instance_server(command_line_epubs):
    """Keep one GUI instance and forward later Explorer launches to it."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    try:
        server.bind((INSTANCE_HOST, INSTANCE_PORT))
        server.listen()
        return server
    except OSError:
        server.close()

    # Explorer may start one process for each selected file. Give the first
    # instance time to begin listening, then hand its paths to that instance.
    for _ in range(20):
        try:
            with socket.create_connection((INSTANCE_HOST, INSTANCE_PORT), timeout=0.25) as client:
                client.sendall(json.dumps(command_line_epubs).encode("utf-8"))
            break
        except OSError:
            time.sleep(0.1)

    return None


def receive_open_requests(server):
    while True:
        try:
            client, _ = server.accept()
        except OSError:
            return

        with client:
            data = b""
            while len(data) <= 1_000_000:
                chunk = client.recv(65_536)
                if not chunk:
                    break
                data += chunk

        try:
            received_paths = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue

        if isinstance(received_paths, list):
            valid_paths = [path for path in received_paths if isinstance(path, str)]
            app.after(0, enqueue_epubs, valid_paths)


def set_busy_state(is_busy):
    select_button.config(state="disabled" if is_busy else "normal")
    start_button.config(state="disabled" if is_busy else "normal")


def enqueue_epubs(paths):
    global auto_start_job

    existing_paths = {Path(path).resolve() for path in pending_epubs}
    existing_paths.update(Path(path).resolve() for path in epub_paths)
    new_paths = []

    for path in paths:
        epub_path = Path(path)
        resolved_path = epub_path.resolve()
        if (
            epub_path.suffix.lower() == ".epub"
            and epub_path.is_file()
            and resolved_path not in existing_paths
        ):
            existing_paths.add(resolved_path)
            new_paths.append(str(resolved_path))

    if not new_paths:
        return

    pending_epubs.extend(new_paths)
    lbl_epub.config(text=f"等待處理 {len(pending_epubs)} 本 EPUB")

    if not is_processing:
        if auto_start_job is not None:
            app.after_cancel(auto_start_job)
        # Collect paths from the separate Explorer-launched processes first.
        auto_start_job = app.after(750, start_pending_batch)


def start_pending_batch():
    global auto_start_job

    auto_start_job = None
    if is_processing or not pending_epubs:
        return

    epub_paths.clear()
    epub_paths.extend(pending_epubs)
    pending_epubs.clear()
    start_batch_extract()


def format_batch_summary(successes, failures):
    lines = [
        f"成功 {len(successes)} 本，失敗 {len(failures)} 本。",
    ]

    if successes:
        lines.append("")
        lines.append("成功清單：")
        for result in successes:
            book_name = Path(result.epub_path).stem
            line = f"- {book_name}: {result.image_count} 張"
            if result.recycle_error:
                line += f"（EPUB 未移至資源回收筒：{result.recycle_error}）"
            lines.append(line)

    if failures:
        lines.append("")
        lines.append("失敗清單：")
        for book_name, error in failures:
            lines.append(f"- {book_name}: {error}")

    return "\n".join(lines)


def start_batch_extract():
    global is_processing

    if not epub_paths:
        messagebox.showwarning("缺少資訊", "請選擇 EPUB 檔案")
        return

    total = len(epub_paths)
    progress_bar["maximum"] = total
    progress_bar["value"] = 0
    successes = []
    failures = []
    last_result_dir = None

    is_processing = True
    set_busy_state(True)

    try:
        for index, epub_file in enumerate(epub_paths, start=1):
            base_name = Path(epub_file).stem
            result_dir = Path(epub_file).parent / "result"
            out_path = result_dir / f"{base_name}.cbz"
            last_result_dir = result_dir

            lbl_progress.config(text=f"處理中：{base_name} ({index}/{total})")
            app.update_idletasks()

            try:
                result = extract_images_from_epub(epub_file, str(out_path))
                successes.append(result)
            except Exception as exc:
                print(f"{base_name} 發生錯誤: {exc}")
                failures.append((base_name, str(exc)))

            progress_bar["value"] = index
            app.update_idletasks()
    finally:
        is_processing = False
        set_busy_state(False)

    if failures and not successes:
        lbl_progress.config(text="處理完成，但全部失敗")
        messagebox.showerror("完成", format_batch_summary(successes, failures))
        if pending_epubs:
            app.after(0, start_pending_batch)
        return

    if failures:
        lbl_progress.config(text="處理完成，部分檔案失敗")
        messagebox.showwarning("完成", format_batch_summary(successes, failures))
        if pending_epubs:
            app.after(0, start_pending_batch)
        return

    output_dir_text = str(last_result_dir) if last_result_dir else "result"
    lbl_progress.config(text=f"全部完成，檔案存於 {output_dir_text}")
    messagebox.showinfo("完成", format_batch_summary(successes, failures))
    if pending_epubs:
        app.after(0, start_pending_batch)


def close_application():
    instance_server.close()
    app.destroy()


command_line_epubs = get_epubs_from_command_line()
instance_server = create_primary_instance_server(command_line_epubs)
if instance_server is None:
    sys.exit(0)

app = Tk()
app.title("EPUB 圖片提取器（批次＋進度＋自動輸出）")
app.geometry("520x280")
app.protocol("WM_DELETE_WINDOW", close_application)

epub_paths = []
pending_epubs = []
auto_start_job = None
is_processing = False

select_button = Button(app, text="選擇 EPUB 檔案（可多選）", command=choose_epubs, width=40)
select_button.pack(pady=15)

lbl_epub = Label(app, text="尚未選擇", fg="gray")
lbl_epub.pack()

start_button = Button(
    app,
    text="開始批次提取（輸出到 result 資料夾）",
    command=start_batch_extract,
    bg="green",
    fg="white",
    width=40,
)
start_button.pack(pady=20)

progress_bar = ttk.Progressbar(app, length=420, mode="determinate")
progress_bar.pack(pady=10)

lbl_progress = Label(app, text="", fg="blue")
lbl_progress.pack()

threading.Thread(target=receive_open_requests, args=(instance_server,), daemon=True).start()

if command_line_epubs:
    enqueue_epubs(command_line_epubs)

app.mainloop()
