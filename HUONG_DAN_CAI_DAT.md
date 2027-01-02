# ✨ Hướng Dẫn Sử Dụng **VTuber AI Studio v1.3** *(Bản 1-Click Chuyên Biệt Windows 10 LTSC)*
*(Tối ưu chuyên biệt cho máy chạy riêng: **i5-9400F / 16GB RAM / GTX 1660 6GB / SSD 256GB `C:` + HDD 1TB `D:`**)*

Bạn **KHÔNG cần biết lập trình**, **KHÔNG cần cài tay từng phần mềm** và **KHÔNG sợ lỗi cửa sổ đen tự tắt**. Dù cài trên **Windows 10 LTSC mới trắng tinh**, chỉ cần tải file ZIP và bấm đúng **1 nút**!

---

## 🚀 Cách Cài Đặt Lần Đầu Trên Windows 10 LTSC Trắng (1 Cú Click)

1. Tải file **`vtuber-ai-studio.zip`** về thư mục `Downloads` (giải nén ra hay bấm thẳng vào `1_CAI_DAT_TU_DONG.bat` bên trong file ZIP đều được — bộ cài tự nhận diện, gỡ chặn và chuyển gọn về **`C:\vtuber-ai-studio`**).
2. Nháy đúp vào **`1_CAI_DAT_TU_DONG.bat`** rồi bấm **Yes** ở hộp thoại xin quyền Admin (chỉ hỏi đúng 1 lần).
3. Ngồi chờ **10–15 phút** để máy tự tải và cài trọn bộ từ A–Z (không cần Microsoft Store hay `winget`):
   * **Nền tảng Windows 10 LTSC:** Visual C++ 2015–2022 x64, Git, 7-Zip, Google Chrome (nếu máy chỉ có IE cũ), tắt chế độ tự Sleep/Hibernate, mở sẵn Firewall cổng `8765`.
   * **Bộ xử lý Video & AI:** Python 3.11.9, FFmpeg + FFprobe, **Deno** (chống YouTube chặn `yt-dlp`), CUDA 12 / cuDNN 9 gọn nhẹ, **tải sẵn model nghe tiếng Việt `Faster-Whisper medium` (~1.5GB)**, **Ollama + `qwen2.5:7b-instruct-q3_K_M` (~3.8GB)**, AnimeFace & Cloudflared.
   * **Điều khiển & phòng mất điện:** Cài sẵn cả **Tailscale** và **RustDesk** (chạy nền cấp Windows Service ngay từ màn hình khóa), bật **Windows Task Scheduler** tự khởi động lại 24/7, kiểm tra Driver NVIDIA GTX 1660 (`>= 551`) và **tự chạy test render 1 video mẫu** đảm bảo ra kết quả 100%.
4. Cài xong, trình duyệt sẽ tự bật màn hình **`🪄 Cài đặt 1-Click`** và đặt sẵn **5 icon cực gọn ngoài Desktop**:
   * `1. Chay VTuber AI Studio 24-7`
   * `2. Mo Bang Dieu Khien Web`
   * `3. Mo Kho Tu Lieu (O D)`
   * `4. Mo Link Dieu Khien Tu Xa`
   * `5. Kiem Tra & Sua Loi Nhanh`

---

## 📂 Kho 3 Ngăn Siêu Gọn Trên Ổ `D:\VTuberAIStudio_Data`

Toàn bộ file tạm, file VOD tải dở và log kỹ thuật đều được giấu gọn trong thư mục ẩn `.system_cache`. Khi mở ổ `D:\VTuberAIStudio_Data` bạn chỉ thấy đúng **3 ngăn tiếng Việt rõ ràng**:

1. **`1_NGUON_VIDEO/`** — Thả video nguồn (không bao giờ bị tự xóa):
   * `1_Livestream_Highlight/` — Video livestream cắt highlight phản ứng, tấu hài.
   * `2_Ke_Chuyen_Story/` — Video **Kể chuyện / Tâm sự**: AI tự đổi sang thuật toán **giữ liền mạch cốt truyện** (Mở đầu → Diễn biến → Cao trào/Kết), không cắt cụt câu kể và tự chèn Phân cảnh B-Roll + SFX minh họa!
   * `3_Nguon_Khac/` — Các nguồn phụ khác.
2. **`2_KHO_TAI_NGUYEN_DUNG_LAI/`** — Kho dùng đi dùng lại (có thể kéo thả nhiều file ngay trên Web UI):
   * `1_Phan_Canh_BRoll/` — Các phân cảnh minh họa & chuyển cảnh dùng lại (`hai_huoc`, `kich_tinh`, `bat_ngo`, `chill_buon`, `chuyen_canh`).
   * `2_SFX_Am_Thanh/` — Hiệu ứng âm thanh theo cảm xúc (`funny`, `shock`, `fail`, `hype`).
   * `3_Meme_Hieu_Ung/` — Video/GIF Meme (thêm chữ `green` vào tên file để tự xóa phông xanh).
   * `4_Intro_Outro_Logo/` — Logo góc màn hình, Intro, Outro.
3. **`3_VIDEO_XUAT_RA/`** — Thành phẩm đã cắt sẵn:
   * `1_Shorts_Doc_9_16/` — Clip dọc đăng YouTube Shorts, TikTok, Reels.
   * `2_Video_Ngang_16_9/` — Video dài tổng hợp 16:9 đăng YouTube & Facebook.

---

## ⚡ Cơ Chế Tự Phục Hồi 100% Khi Mất Điện Đột Ngột

* **Trên BIOS mainboard (làm 1 lần duy nhất):** Bật mục **`Restore on AC/Power Loss` → `Power On`** để hễ nhà có điện là máy i5-9400F tự kích nguồn.
* **Khi máy tự bật lại:**
  1. Windows 10 LTSC tự vào thẳng Desktop, **Tailscale** và **RustDesk** tự bật ở cấp Service để bạn kết nối từ máy chính bất cứ lúc nào.
  2. **Task Scheduler** tự khởi động `VTuber AI Studio` (đã tắt giới hạn 72 giờ của Windows).
  3. Hệ thống tự dọn file `.part` tải dở, **tự mở khóa các video đang tải/cắt/đăng dở trong SQLite** để làm tiếp không bỏ sót, chờ Router Wi-Fi có mạng trở lại rồi nhắn báo cáo kèm link **Tailscale** thẳng về kênh Discord của bạn!
