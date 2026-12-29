# ✨ Hướng Dẫn Sử Dụng **VTuber AI Studio v1.2** *(Bản 1-Click Không Cần Biết Code)*
*(Thiết kế riêng cho máy phụ **i5-9400F / 16GB RAM / GTX 1660 6GB / SSD 256GB `C:` + HDD 1TB `D:`** đặt ở xa)*

Bạn **KHÔNG cần biết lập trình**, **KHÔNG cần gõ lệnh** và **KHÔNG bao giờ phải mở file cấu hình bằng Notepad**. Mọi thứ chỉ cần nháy đúp chuột theo số `1 → 2 → 3`!

---

## 🚀 Cách Cài Đặt Lần Đầu Tiên (Chỉ 3 Phút)

1. Giải nén thư mục **`vtuber-ai-studio`** vào ổ **`C:\vtuber-ai-studio`** (ổ SSD 256GB) trên chiếc máy tính rảnh của bạn.
   * Phần mềm sẽ **tự động** giữ AI & Database trên **ổ `C:` (SSD 256GB)** để chạy cực nhanh, và **tự động đẩy toàn bộ Video tải về, File tạm & Clip sang ổ `D:\VTuberAIStudio_Data` (HDD 1TB)** để không bao giờ làm đầy hay mòn ổ SSD!
   * *(Mẹo nhỏ: Hãy đảm bảo Driver card màn hình NVIDIA GTX 1660 trên máy từ bản **551 trở lên** để mở tăng tốc phần cứng NVENC nhanh nhất).*
2. Nháy đúp vào nút số 1: **`1_CAI_DAT_TU_DONG.bat`**
   * Ngồi chơi 5–10 phút để máy tự tải Python, FFmpeg, bộ tăng tốc CUDA GTX 1660 gọn nhẹ, Ollama + AI tiếng Việt và bật chế độ tự chạy ngầm 24/7 mỗi khi mở máy.
3. Ngay khi cài xong, trình duyệt sẽ tự bật màn hình **`🪄 Cài đặt 1-Click`**:
   * **Bước 1 — Kênh YouTube:** Dán link kênh YouTube của bạn → bấm **Lưu kênh**.
   * **Bước 2 — 1-Click Lấy API AI (Dạy ngược AI trong máy):**
     1. Bấm nút **`🔑 1. Mở trang lấy mã Gemini API`** → bấm nút xanh **Create API key** → bấm **Copy**.
     2. Quay lại bấm **`📋 2. Tự Dán & Kết nối`** → Xong! (5 buổi live đầu API sẽ cắt mẫu chuẩn để làm giáo án dạy cho AI trong máy chạy miễn phí 24/7!).
   * **Bước 3 — 1-Click Tạo Bot & Tự Lập Kênh Discord (Điều khiển từ xa trên điện thoại/máy chính):**
     1. Bấm nút **`🤖 1. Mở trang tạo Bot Discord mới`** → đặt đại 1 cái tên *(tên và ảnh đại diện sửa lại lúc nào cũng được)*.
     2. Bấm mục **Bot** ở cột trái → bật công tắc **Message Content Intent** → bấm **Reset Token → Copy**.
     3. Quay lại bấm **`📋 2. Tự Dán Token`** → bấm nút xanh **`➕ 3. Mời Bot vào Server`** → bấm nút vàng **`✨ 4. Tự tạo kênh #duyet-video-ai & Bật Bot`**.
     4. Điện thoại của bạn sẽ tinh tinh tin nhắn chào mừng ngay lập tức (không cần mò mẫm ID kênh!).

---

## 🎮 Các Tính Năng Thông Minh Đã Tích Hợp Sẵn

### 1. ⏸️ Đủ 5 Video Chưa Đăng Thì Tự Dừng Làm
* Hễ có đủ **5 video** đã dựng xong mà bạn chưa bấm **Đăng** hoặc **Không đăng**, máy phụ sẽ **tự động tạm nghỉ** không tải thêm livestream mới để giữ máy mát và không đầy ổ cứng.
* Ngay khi bạn rảnh tay mở điện thoại bấm **`✅ Đăng ngay`** hoặc **`❌ Không đăng`** cho vơi xuống dưới 5 video, máy phụ **tự động thức dậy làm tiếp**! *(Bạn có thể đổi con số 5 này trong mục Cài đặt bất cứ lúc nào).*

### 2. 📝 Từ Chối Có Lý Do (1 Chạm Để Dạy AI Khôn Lên)
* Khi có clip chưa ưng ý, bạn bấm **`❌ Không đăng`**:
  * Trên **Discord điện thoại** lẫn **Web** đều hiện sẵn các nút chọn nhanh 1 chạm: *`🥱 Đoạn nhạt`*, *`✂️ Cắt cụt câu`*, *`💤 Đang AFK`*, *`🔊 Phụ đề/Meme chưa hợp`*, hoặc nút *`✍️ Tự gõ lý do riêng`* (VD: *"Đừng cắt lúc mình đang đọc donate cuối buổi"*).
* AI sẽ ghi nhớ chính xác lý do bạn chê để buổi live sau không lặp lại lỗi đó nữa!

### 3. 🌐 Máy Phụ Đặt Ở Xa (Khác Mạng Wi-Fi) Điều Khiển Thế Nào?
* **Cách 1 — Qua Discord (Tiện nhất, 0 cần mở mạng):**
  * Xem video preview trực tiếp trên Discord, bấm **`✏️ Sửa tiêu đề`**, **`✅ Đăng ngay`** hoặc **`❌ Không đăng`**.
  * Gõ lệnh ngắn ngay trong kênh Discord:
    * `!status` — Xem máy phụ đang làm gì, hàng chờ `X/5`, % ổ `SSD C:` & `HDD D:`
    * `!link <link_youtube>` — Gửi 1 video YouTube bất kỳ từ xa bảo máy phụ cắt clip
    * `!mau <link_youtube>` — Gửi video mẫu bạn thích để AI bắt chước phong cách
    * `!day` — Bảo API Cloud chấm bài & dạy thêm kinh nghiệm cho AI trong máy
    * `!donrac` — Dọn sạch file tạm từ xa
    * `!web` — Máy phụ tự mở **đường link Web HTTPS từ xa** và gửi link ngay vào kênh Discord cho bạn!
* **Cách 2 — Qua Giao diện Web Từ Xa:**
  * Bấm `!web` trên Discord (hoặc nháy đúp **`4_MO_DIEU_KHIEN_TU_XA.bat`** trên máy phụ) để mở toàn bộ bảng điều khiển trên máy chính ở xa: xem video Full HD, **tải Meme / Sound FX từ máy chính lên máy phụ ngay trên trình duyệt** mà không cần cầm USB sang cắm!

---

## 📁 4 Nút Chạy Nhanh Trong Thư Mục
* **`1_CAI_DAT_TU_DONG.bat`** — Chạy 1 lần duy nhất lúc mới tải về.
* **`2_CHAY_STUDIO_24_7.bat`** — Bật hệ thống chạy 24/7 (cũng đã tự động bật cùng Windows mỗi khi mở máy).
* **`3_MO_BANG_DIEU_KHIEN.bat`** — Mở nhanh bảng điều khiển trên màn hình máy phụ.
* **`4_MO_DIEU_KHIEN_TU_XA.bat`** — Lấy link HTTPS để điều khiển máy phụ từ máy tính/điện thoại ở xa.
