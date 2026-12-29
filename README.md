# ✨ VTuber AI Studio v1.2 — Bản 1-Click 24/7 Không Cần Biết Code

Hệ thống tự động canh livestream kết thúc, bóc phụ đề tiếng Việt (`Faster-Whisper int8_float32`), chọn highlight & đặt tiêu đề theo mô hình **API Cloud dạy ngược Local Ollama**, tự cắt dựng **Video Dọc 9:16 (Shorts / Reels / TikTok)** & **Video Dài 16:9 (YouTube / Facebook)** bằng **GTX 1660 NVENC**, chèn Meme xóa phông xanh & Sound FX, chốt chặn **đủ 5 video chưa đăng tự tạm nghỉ**, và điều khiển máy phụ từ xa qua **Discord Bot & Web HTTPS Tunnel**.

> 📖 **Xem hướng dẫn sử dụng chi tiết cho người không biết code tại:** [`HUONG_DAN_CAI_DAT.md`](./HUONG_DAN_CAI_DAT.md)

## Tối ưu chuyên biệt cho cấu hình máy phụ
- **CPU / RAM:** Intel Core `i5-9400F` (6 nhân / 6 luồng) • `16GB DDR4`
- **GPU:** NVIDIA `GTX 1660 6GB VRAM` (`TU116` — `int8_float32` CUDA 12 gọn nhẹ không cần PyTorch 5GB + khóa tuần tự `gpu_lock` + `h264_nvenc`)
- **Lưu trữ tách đôi tự động:**
  - **Ổ `C:` (SSD 256GB):** Mã nguồn, `.venv`, SQLite WAL `data_ssd/studio.db`, weights Ollama (`qwen2.5:7b-instruct-q3_K_M`) & Faster-Whisper (load ~3 giây, 0 hao mòn ghi video tạm).
  - **Ổ `D:` (HDD 1TB):** `D:/VTuberAIStudio_Data` (VOD tải về chuẩn H.264 `avc1`, file tạm render, clip xuất ra, kho Meme & SFX — giữ ổ luôn `<= 80%`).

## 4 Nút Chạy Nhanh 1-Click (Windows 10/11)
1. **`1_CAI_DAT_TU_DONG.bat`** — Cài đặt tự động từ A–Z và mở thẳng màn hình **🪄 Cài đặt 1-Click**.
2. **`2_CHAY_STUDIO_24_7.bat`** — Chạy ngầm 24/7 tự động khởi động lại sau 5 giây nếu gặp sự cố.
3. **`3_MO_BANG_DIEU_KHIEN.bat`** — Mở nhanh bảng điều khiển trên trình duyệt.
4. **`4_MO_DIEU_KHIEN_TU_XA.bat`** — Mở link HTTPS Cloudflare để điều khiển máy phụ đặt ở xa (khác mạng Wi-Fi) và tự gửi link về Discord.
