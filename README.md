# PromptReel

Phân tích video bằng Gemini rồi viết thành prompt chi tiết cho các model tạo video AI (**Veo**, **Grok**, **Claude**...).
Tạo hàng loạt biến thể, tách lời thoại theo từng clip và quản lý thư viện prompt ở cùng một nơi.

Prompt được dựng lại từ nội dung hình ảnh và âm thanh của video (reverse prompting), không phải prompt gốc của tác giả.

## Cài đặt nhanh (Windows)
1. Cài **Python 3.11 trở lên** từ https://www.python.org/downloads/ (khi cài nhớ tick **"Add python.exe to PATH"**).
2. (Nên có) Cài **ffmpeg**: mở PowerShell, chạy `winget install Gyan.FFmpeg`.
3. Giải nén thư mục, bấm đúp **`install.bat`**. Khi Notepad mở file `.env`, dán API key vào dòng `GEMINI_API_KEY=` rồi lưu.
   Tạo key ở https://aistudio.google.com → Get API key (project chưa bật thanh toán sẽ dùng gói free).
4. Bấm đúp **`run.bat`**, trình duyệt sẽ tự mở http://127.0.0.1:7860.

Cài thủ công: `pip install -r requirements.txt`, rồi `copy .env.example .env` và điền key.

## Giao diện

**Phân tích video**: upload file hoặc dán link, nhận prompt chi tiết.

![Phân tích video](screenshots/1_phan-tich-video.png)

**Tách đoạn**: chia lời thoại dài thành nhiều prompt vừa một clip 8 giây.

![Tách đoạn](screenshots/4_tach-doan.png)

**Thư viện prompt**: nhập prompt từ Google Flow và tạo biến thể.

![Thư viện prompt](screenshots/2_thu-vien-prompt.png)

**Tạo hàng loạt**: từ vài video mẫu, viết nhiều prompt cùng phong cách.

![Tạo hàng loạt](screenshots/3_tao-hang-loat.png)

## Các tab

| Tab | Việc | Tốn API |
|---|---|---|
| **Phân tích video** | Upload file hoặc dán link TikTok/Facebook → prompt tiếng Việt (tuỳ chọn thêm tiếng Anh), negative prompt, thông số, gợi ý bài đăng, prompt theo từng đoạn 8 giây | 1 lượt (+1 nếu bật tiếng Anh) |
| **Tách đoạn** | Chia prompt có lời thoại dài trong `{ }` thành nhiều prompt vừa 1 clip | Không |
| **Thư viện prompt** | Nhập prompt từ Google Takeout (Google Flow) và tạo biến thể mới từ prompt mẫu | Chỉ bước tạo biến thể |
| **Danh sách prompt** | Tìm kiếm không dấu, lọc theo nguồn, đánh giá, dùng làm mẫu | Không |
| **Tạo hàng loạt** | Từ 3-5 video mẫu, viết nhiều prompt mới cùng phong cách, không trùng nội dung | ≈ 0,2-0,3 USD / 50 prompt |
| **Tải video** | Tải MP4 hoặc MP3 từ link TikTok/Facebook công khai | Không |
| **Lịch sử** | Xem lại kết quả theo API key đang dùng | Không |

Kết quả ở các tab tạo prompt đều tải được dạng **.csv** (mở bằng Excel), **.txt** và **.zip** (mỗi prompt một file).

## Tách đoạn 8 giây (Veo 3 / Google Flow)

Veo 3 trên Flow tạo tối đa 8 giây mỗi clip. Video dài được tách thành nhiều prompt, mỗi đoạn là một prompt đầy đủ
(nhân vật, giọng, bối cảnh) với đúng phần lời thoại của đoạn đó; từ đoạn 2 có câu nối mạch. Trên Flow, tạo đoạn 1
rồi dùng **Extend** và dán đoạn tiếp theo. Đổi độ dài clip bằng `VEO_CLIP_SEC` trong `.env` (mặc định 8).

## Thư viện prompt

Giải nén Google Takeout của Google Flow vào `media_google_flow/` (đổi bằng `FLOW_DIR` trong `.env`), bấm
**Nhập dữ liệu**. Bấm **Tạo biến thể** để AI viết prompt mới tương tự:

- *Chỉ đổi lời thoại*: giữ nguyên cảnh và nhân vật của mẫu, mỗi lượt gọi 20 lời thoại.
- *Đổi cả cảnh và lời thoại*: mỗi lượt gọi 10 prompt đầy đủ.
- Biến thể được lưu vào thư viện; lần sau AI được dặn tránh và app tự loại lời thoại giống hơn 80%.
- Đánh giá tốt / không dùng: lần tự chọn mẫu sau ưu tiên prompt tốt, bỏ qua prompt không dùng.

## Dòng lệnh
```
python cli.py video.mp4 --target veo
python cli.py video.mp4 --target grok --platform tiktok --scenes --english
python cli.py --from-json samples/sample_analysis.json --target claude   # thử template, không gọi API
python cli.py "<link>" --save mp4        # hoặc --save mp3, lưu vào thư mục downloads
python cli.py --usage                    # xem tổng token/chi phí đã dùng
```
`--target`: veo | grok | claude, `--platform`: none | tiktok | facebook_reels | facebook_feed

Nếu link lỗi, cập nhật: `pip install -U "yt-dlp[curl-cffi]"`.

## Cấu trúc
| File | Việc |
|---|---|
| `promptreel/video.py` | Kiểm tra định dạng/dung lượng/độ dài, metadata (ffmpeg → OpenCV dự phòng), tách cảnh (PySceneDetect) |
| `promptreel/analyzer.py` | Upload video lên Gemini File API, ép JSON theo schema, thử lại khi lỗi; dịch sang tiếng Anh |
| `promptreel/prompt_builder.py` | Template Veo / Grok / Claude, preset nền tảng, thông số, negative prompt, gợi ý đăng bài |
| `promptreel/segments.py` | Tách prompt theo đoạn 8 giây |
| `promptreel/textutil.py` | Đọc / thay lời thoại trong `{ }`, đếm chữ |
| `promptreel/library.py` | Thư viện prompt: nhập Google Flow, tạo biến thể, tìm kiếm |
| `promptreel/batch.py` | Tạo prompt hàng loạt từ video mẫu |
| `promptreel/presets.json` | Preset TikTok/Facebook, sửa ở đây khi quy cách nền tảng thay đổi |
| `promptreel/downloader.py` | Tải video từ link TikTok / Facebook (yt-dlp) |
| `promptreel/history.py` | Lịch sử và thống kê token/chi phí (SQLite `history.db`) |
| `app.py` / `cli.py` | Giao diện web Gradio / script dòng lệnh |

## Chi phí
- Phân tích: 1 lượt gọi (≈ 0,015-0,03 USD/video tùy độ dài). Gợi ý đăng bài nằm chung lượt này.
- Bản tiếng Anh: thêm 1 lượt nhỏ (chỉ text).
- Đổi model đích / nền tảng bằng nút "Viết lại prompt" không gọi lại API (trừ khi bật tiếng Anh).
- Giới hạn chi tiêu trong `.env`: `DAILY_CALL_LIMIT` (lượt/ngày), `DAILY_BUDGET_USD` (USD/ngày), `MAX_OUTPUT_TOKENS`.
