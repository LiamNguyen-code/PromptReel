# Kế hoạch: Tool Video AI → Prompt (Reverse Prompting)

> Cập nhật: 15/12/2026. Giá và tên model của Google thay đổi rất nhanh, hãy kiểm tra lại trang giá chính thức trước khi trả tiền.

## 1. Mục tiêu

Người dùng đưa vào một video (đặc biệt là video do AI tạo), tool phân tích video và trả ra **prompt tiếng Việt** để tạo lại một video tương tự trên các model đích: **Veo**, **Grok** và **Claude** (Claude không tự tạo video, chỉ dùng để chỉnh sửa và mở rộng prompt). Video đầu vào giới hạn **tối đa 15 giây**. Có thêm chế độ tạo prompt cho video **TikTok** và **Facebook** (video dọc 9:16, mở đầu thu hút, nhịp nhanh), xem mục 2.1.

**Lưu ý quan trọng:** không thể khôi phục đúng prompt gốc, vì thông tin đó không nằm trong file video. Tool chỉ có thể **mô tả lại video thật chi tiết rồi viết thành prompt** (reverse prompting). Cần nói rõ điều này với người dùng.

---

## 2. Danh sách tính năng

### MVP (bắt buộc làm trước)
- [ ] Upload file video (mp4, mov, webm), giới hạn độ dài **≤ 15 giây** (dài hơn thì báo lỗi, yêu cầu cắt ngắn) và dung lượng
- [ ] Phân tích video bằng AI: chủ thể, hành động, bối cảnh, ánh sáng, màu sắc, phong cách, chuyển động camera
- [ ] Xuất kết quả dạng JSON có cấu trúc (subject, action, setting, lighting, style, camera, mood...)
- [ ] Ghép JSON thành 1 prompt hoàn chỉnh (tiếng Việt)
- [ ] Nút copy prompt

### Giai đoạn 2
- [ ] Giao diện web đơn giản (Gradio hoặc Streamlit)
- [ ] Tách video thành nhiều cảnh (scene), mỗi cảnh một prompt riêng
- [ ] Template prompt cho 3 model đích: Veo (câu văn điện ảnh), Grok (đoạn ngắn, rõ hành động), Claude (prompt có cấu trúc để chỉnh sửa)
- [ ] Tùy chọn xuất thêm bản tiếng Anh (prompt tiếng Anh thường cho kết quả ổn định hơn trên một số model)
- [ ] Chọn **nền tảng đăng** (TikTok, Facebook Reels, Facebook bài đăng thường) để tự thêm khung hình dọc, hook 3 giây đầu, nhịp nhanh vào prompt
- [ ] Gợi ý đăng bài kèm theo: caption, hashtag, ý tưởng hook thay thế
- [ ] Gợi ý negative prompt và thông số (tỉ lệ khung hình, độ dài, fps)
- [ ] Cho người dùng chỉnh sửa prompt trước khi copy

### Giai đoạn 3 (tùy chọn, tốn kém hơn)
- [ ] Nhận link video (yt-dlp), cần cân nhắc bản quyền và điều khoản nền tảng
- [ ] Trích lời thoại bằng Whisper (nếu video có tiếng) và đưa vào prompt
- [ ] Đo hướng chuyển động camera bằng optical flow (OpenCV) để prompt chính xác hơn
- [ ] Lưu lịch sử, tài khoản người dùng
- [ ] Nút "Tạo thử video" bằng model tạo video, rồi so sánh độ giống (CLIP) để tự chỉnh prompt
- [ ] Hệ thống đăng nhập, giới hạn lượt dùng, thanh toán (nếu bán cho người khác)

### 2.1. Chế độ prompt cho video TikTok / Facebook

Ở bước Tùy chọn, người dùng chọn thêm **nền tảng đăng**. Bước phân tích video giữ nguyên, chỉ cách viết prompt thay đổi:

| Nền tảng | Khung hình | Cách viết prompt |
|---|---|---|
| TikTok | dọc 9:16 | Hook ngay 1-3 giây đầu, nhịp nhanh, cắt cảnh gọn, chủ thể ở giữa khung |
| Facebook Reels | dọc 9:16 | Giống TikTok, thêm gợi ý chữ phụ đề vì nhiều người xem khi tắt tiếng |
| Facebook (bài đăng thường) | vuông 1:1 hoặc dọc 4:5 | Bố cục gọn, dễ xem trên bảng tin, mở đầu rõ nội dung |
| Không chọn | giữ như video gốc | Prompt chung |

Khi chọn TikTok hoặc Facebook, prompt được bổ sung:
- Dòng khung hình ("video dọc 9:16"), bố cục chủ thể ở giữa, chừa chỗ cho chữ và các nút của ứng dụng.
- Hook: một hình ảnh hoặc chuyển động gây chú ý trong 1-3 giây đầu.
- Nhịp nhanh, phù hợp video ngắn (giới hạn của tool là 15 giây).
- Gợi ý chữ trên màn hình (phụ đề) và kiểu âm thanh.

Kèm theo là **gợi ý đăng bài** do AI viết: caption ngắn, 3-5 hashtag, 1-2 ý tưởng hook thay thế. Đây chỉ là nội dung phụ để tham khảo, tool không tự đăng bài.

Lưu ý khi làm:
- Tỉ lệ khung hình, độ dài tối đa và cách hiển thị của TikTok và Facebook thay đổi theo thời gian. Các con số trong bảng là mức phổ biến, **chưa kiểm chứng**; cần xem trang hỗ trợ chính thức của từng nền tảng trước khi chốt preset.
- Model tạo video phải hỗ trợ khung hình dọc. Veo và Grok đều có tùy chọn tỉ lệ khung hình, nhưng cần kiểm tra giá trị được hỗ trợ trong tài liệu hiện hành.
- Nếu video gốc là 16:9, prompt sẽ mô tả lại bố cục cho khung dọc. Video mới tạo ra không phải bản cắt từ video gốc.
- Cần test thật: tạo video từ prompt rồi xem trên điện thoại, kiểm tra chủ thể có bị nút của ứng dụng che không.

---

## 3. Kiến trúc và luồng xử lý

```
Upload video
   -> Kiểm tra (độ dài, dung lượng, định dạng)
   -> Tiền xử lý (ffmpeg: lấy metadata, tách cảnh bằng PySceneDetect)
   -> Phân tích bằng Gemini (video -> JSON mô tả)
   -> Viết prompt theo template của model đích
   -> Hiển thị + chỉnh sửa + copy
```

| Bước | Việc làm | Công cụ |
|---|---|---|
| 1. Nhập | Nhận file, kiểm tra hợp lệ | Gradio / FastAPI |
| 2. Tiền xử lý | Metadata, tách cảnh, (tùy chọn) lấy keyframe | ffmpeg, PySceneDetect, OpenCV |
| 3. Phân tích | Gửi video cho AI, yêu cầu trả JSON | Gemini API (File API) |
| 4. Viết prompt | Ghép JSON thành prompt tiếng Việt theo template | Gemini hoặc model khác |
| 5. Xuất | Hiển thị, copy, lưu | Giao diện web |

---

## 4. Các bước làm (lộ trình)

### Bước 0: Chuẩn bị (0,5 ngày)
1. Cài Python 3.11+, ffmpeg.
2. Tạo tài khoản Google, vào Google AI Studio (aistudio.google.com).
3. Tạo API key. Bắt đầu bằng gói free để thử.
4. Chuẩn bị 5-10 video mẫu (nhiều thể loại: người, phong cảnh, hoạt hình, camera chuyển động).

### Bước 1: Script chạy dòng lệnh (1-2 ngày)
1. Upload video bằng Gemini File API.
2. Viết system prompt yêu cầu AI trả JSON với các trường cố định.
3. Parse JSON, ghép thành prompt.
4. Thử với video mẫu, đọc kết quả và chỉnh system prompt đến khi ổn.

### Bước 2: Giao diện web (1-2 ngày)
1. Dùng Gradio: ô upload, dropdown chọn model đích, ô hiển thị prompt, nút copy.
2. Thêm thanh tiến trình và xử lý lỗi (video quá dài, API lỗi, JSON sai).

### Bước 3: Tách cảnh và template (2-3 ngày)
1. Dùng PySceneDetect tách video thành các cảnh.
2. Phân tích từng cảnh, ra prompt riêng cho mỗi cảnh.
3. Viết template riêng cho Veo, Grok và Claude (mỗi model ưa cách viết khác nhau).

### Bước 4: Hoàn thiện (2-3 ngày)
1. Chỉnh prompt trực tiếp trong giao diện, thêm tùy chọn xuất bản tiếng Anh.
2. Lưu lịch sử (SQLite là đủ).
3. Test với nhiều loại video, ghi lại chỗ AI hay sai (thường là chuyển động camera).
4. Thêm preset nền tảng TikTok/Facebook (mục 2.1), test bằng cách tạo thử video dọc 9:16 và xem trên điện thoại.

### Bước 5: Đưa lên mạng (tùy chọn)
1. Tách backend (FastAPI) và frontend (Next.js) nếu cần.
2. Deploy lên VPS hoặc dịch vụ cloud, thêm đăng nhập và giới hạn lượt dùng để kiểm soát chi phí.

---

## 5. Cần mua / đăng ký gì

### Bắt buộc
| Hạng mục | Dùng để | Chi phí |
|---|---|---|
| **Gemini API (Google AI Studio)** | Phân tích video, viết prompt | Trả theo lượng dùng, xem mục 6 |
| Thẻ thanh toán quốc tế (Visa/Mastercard) | Nạp tiền cho Gemini API | Phí thẻ của ngân hàng |

### Miễn phí
- Python, ffmpeg, OpenCV, PySceneDetect, Gradio/Streamlit, FastAPI, SQLite
- Whisper (chạy local) nếu cần lấy lời thoại
- Google AI Studio (giao diện web) dùng miễn phí. Chỉ Gemini API bị tính tiền.

### Tùy chọn
| Hạng mục | Khi nào cần | Chi phí tham khảo |
|---|---|---|
| Model tạo video (Veo / Gemini Omni Flash...) | Chỉ khi làm nút "Tạo thử video" | Khoảng 0,10 USD/giây video trở lên, không có ở gói free |
| VPS / cloud hosting | Khi đưa tool lên mạng cho nhiều người dùng | Tùy cấu hình, từ vài USD/tháng |
| Tên miền | Khi làm web công khai | Vài USD đến vài chục USD/năm |
| Claude / GPT API | Nếu muốn dùng model khác viết prompt | Trả theo token |

---

## 6. Chi phí chi tiết

### 6.1. Cách trả tiền Gemini API
- Tài khoản mới bắt đầu ở **Free Tier** (có giới hạn tốc độ; dữ liệu có thể bị Google dùng để cải thiện sản phẩm).
- Lên **Paid Tier** bằng cách liên kết tài khoản thanh toán và **nạp trước (Prepay)** tối thiểu khoảng **5-10 USD** (các trang tài liệu của Google ghi mức khác nhau, hãy xem số thật trên trang Billing của bạn).
- Chi phí được trừ dần vào số dư. Số dư về 0 thì API key ngừng chạy (lỗi 402) đến khi nạp thêm, nên **không lo bị tính vượt số đã nạp** (trừ độ trễ khoảng 10 phút của hệ thống tính tiền).
- Credit chưa dùng hết hết hạn sau 12 tháng và không hoàn lại.
- Gói trả phí: dữ liệu không bị dùng để cải thiện sản phẩm của Google. Quan trọng nếu video là nội dung riêng tư.

### 6.2. Giá model phân tích (dòng Gemini Flash)
- Giá giới thiệu: khoảng **0,75 USD (input) / 3,75 USD (output) mỗi 1 triệu token**, áp dụng đến hết **31/12/2026**.
- Từ **1/1/2027**: giá chuẩn khoảng **1,5 USD / 7,5 USD mỗi 1 triệu token**.
- Dòng Pro hoặc Gemini 4 đắt hơn, chỉ dùng khi bản Flash mô tả chưa đạt.

### 6.3. Ước tính chi phí mỗi video (bản Flash, giá chuẩn từ 1/1/2027)
Giả định: video 15 giây (giới hạn của tool) ≈ 4.000 token input, thêm vài trăm token chỉ dẫn, output ≈ 1.000 token (prompt tiếng Việt có thể tốn nhiều token hơn tiếng Anh).

| Hạng mục | Ước tính |
|---|---|
| Input (≈ 4.500 token) | ≈ 0,007 USD |
| Output (≈ 1.000 token) | ≈ 0,0075 USD |
| **Tổng mỗi video** | **≈ 0,015 USD (khoảng 400 đồng)** |

Đây chỉ là ước lượng. Phân tích theo từng cảnh hoặc gọi lại nhiều lần sẽ tốn thêm. Chế độ TikTok/Facebook thêm caption và hashtag, tức vài trăm token output nữa, khoảng 0,002 USD mỗi video.

### 6.4. Bảng chi phí theo quy mô

| Quy mô | Số video | Chi phí phân tích (ước tính) |
|---|---|---|
| Thử nghiệm | 200 video | ≈ 3 USD |
| Cá nhân dùng thường xuyên | 1.000 video/tháng | ≈ 15 USD |
| Web có người dùng | 10.000 video/tháng | ≈ 150 USD (chưa tính server) |

**Gợi ý ngân sách ban đầu: nạp 5-10 USD là đủ để làm và test toàn bộ MVP.**

### 6.5. Chi phí tạo video (chỉ nếu thêm tính năng "Tạo thử")
- Không có ở gói free của Gemini API, mọi giây video đều bị tính tiền.
- Mức giá tham khảo: khoảng **0,10 USD/giây** (Gemini Omni Flash, Veo 3.1 Fast); các gói chất lượng cao hơn đắt hơn nhiều (có nguồn ghi 0,05-0,60 USD/giây).
- Clip 8 giây ≈ **0,8 USD trở lên**, thực tế thường gấp 3-10 lần vì phải tạo nhiều lần mới ưng.
- **Lưu ý:** theo một bài tổng hợp giá bên thứ ba, các endpoint Veo 3.1 Preview trên Gemini API đã bị tắt từ 22/10/2026 và Google khuyên dùng Gemini Omni. Cần kiểm tra lại tài liệu chính thức của Google.
- **Grok:** chưa kiểm tra giá và cách gọi API tạo video của Grok, cần xem tài liệu chính thức của xAI trước khi tích hợp.
- **Claude:** không tạo video, chỉ dùng để chỉnh sửa prompt (tính phí theo token nếu gọi API).
- **Cách tiết kiệm:** không tích hợp, chỉ cho người dùng copy prompt sang Veo/Flow/Grok bằng tài khoản của họ.

### 6.6. Các khoản khác
- Hosting/VPS, tên miền: chỉ khi đưa lên mạng.
- Whisper local: miễn phí (cần máy đủ mạnh, hoặc dùng API trả phí nếu không muốn tự chạy).

---

## 7. Rủi ro và cách giảm

| Rủi ro | Cách xử lý |
|---|---|
| AI mô tả sai chuyển động camera | Gửi cả video thay vì chỉ frame; dùng optical flow; cho người dùng chỉnh tay |
| Chi phí vượt kiểm soát | Dùng Prepay, đặt giới hạn độ dài video và số lượt/ngày, đặt cảnh báo ngân sách |
| JSON AI trả về bị lỗi | Bắt buộc định dạng JSON trong prompt, thử lại khi parse lỗi |
| Quy cách TikTok/Facebook thay đổi (tỉ lệ, độ dài) | Tách preset nền tảng thành file cấu hình riêng, dễ sửa; kiểm tra trang hỗ trợ chính thức định kỳ |
| Bản quyền khi lấy video từ link | Ban đầu chỉ cho upload file; tìm hiểu điều khoản trước khi làm tính năng link |
| Model và giá Google đổi liên tục | Tách phần gọi AI thành một module riêng, dễ đổi model; kiểm tra trang giá định kỳ |
| Video riêng tư bị dùng để huấn luyện | Dùng gói trả phí, không dùng gói free cho dữ liệu nhạy cảm |

---

## 8. Công nghệ đề xuất

- **Ngôn ngữ:** Python
- **Xử lý video:** ffmpeg, OpenCV, PySceneDetect
- **AI phân tích:** Gemini API (nhận video trực tiếp)
- **Giao diện:** Gradio (nhanh nhất) hoặc Streamlit; web lớn hơn thì FastAPI + Next.js
- **Lưu trữ:** SQLite (bắt đầu), sau đó PostgreSQL nếu cần

---

## 9. Mẫu system prompt cho bước phân tích

```
Bạn là chuyên gia reverse-prompt cho video AI.
Xem video và trả về DUY NHẤT một JSON hợp lệ, không có văn bản nào khác, gồm:
{
  "subject": "chủ thể chính và đặc điểm ngoại hình",
  "action": "hành động diễn ra theo thời gian",
  "setting": "bối cảnh, địa điểm, thời điểm",
  "lighting": "ánh sáng, nguồn sáng, tông màu",
  "style": "phong cách (điện ảnh, anime, 3D, tài liệu...)",
  "camera": "góc quay, ống kính, chuyển động camera (pan, tilt, dolly, zoom...)",
  "mood": "không khí, cảm xúc",
  "pacing": "nhịp độ, tốc độ chuyển động",
  "audio": "âm thanh, lời thoại nếu có"
}
Mô tả cụ thể, dùng thuật ngữ điện ảnh, không phỏng đoán điều không thấy trong video.
Viết tất cả giá trị trong JSON bằng tiếng Việt.
```

Sau đó ghép JSON này thành prompt tiếng Việt theo template của model đích (Veo, Grok hoặc Claude), bằng code đơn giản hoặc một bước LLM thứ hai.

---

## 10. Checklist trước khi bắt đầu

- [ ] Có tài khoản Google và đã tạo API key trong AI Studio
- [ ] Có thẻ Visa/Mastercard bật thanh toán quốc tế
- [ ] Đã cài Python và ffmpeg
- [ ] Đã có 5-10 video mẫu để test
- [ ] Đã quyết định: dùng cá nhân hay bán cho người khác
- [ ] Đã đặt ngân sách tối đa và cảnh báo chi tiêu
- [ ] Đã kiểm tra bảng giá Gemini hiện tại trên trang chính thức của Google

---

## 11. Bước tiếp theo

1. Làm Bước 0 và Bước 1 (script dòng lệnh) trước, chưa cần giao diện.
2. Chạy thử với 5-10 video, đánh giá chất lượng prompt, chỉnh system prompt.
3. Khi kết quả ổn mới làm giao diện và các tính năng giai đoạn 2.
4. Giao diện demo (dữ liệu mẫu, chưa gọi AI thật): https://claude.ai/artifact/HfEc8t8JJHBzkNbw2q2SJt . Chỉ chủ tài khoản xem được cho đến khi bật chia sẻ, hoặc dùng file video-to-prompt-demo.html để gửi người khác.
