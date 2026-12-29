# Kho nguyên liệu chèn thêm (Meme, Sound FX, Logo, Intro/Outro)

Thả các file nguyên liệu của bạn vào đúng thư mục bên dưới, AI sẽ TỰ ĐỘNG phát hiện và chọn chèn đúng thời điểm cao trào (cười, giật mình, thua game, pha cháy) cho video đỡ nhàm chán!

## Cấu trúc thư mục:
1. `assets/memes/` — Video meme ngắn (.mp4, .mov, .webm, .gif), nên dài 2-5 giây:
   - `memes/funny/` : Meme tấu hài, cười bò
   - `memes/shock/` : Meme bất ngờ, giật mình, "nani?!", "what?!"
   - `memes/fail/`  : Meme thua game, quê độ, buồn cười ("wasted", "emotional damage"...)
   - `memes/hype/`  : Meme chiến thắng, cháy, ngầu
   - *(Mẹo xóa nền xanh lá tự động)*: Nếu video meme có nền xanh lá (green screen), chỉ cần đặt chữ `green` trong tên file (VD: `cat_laugh_green.mp4`) là AI sẽ tự tách nền xanh!

2. `assets/sfx/` — Hiệu ứng âm thanh (.mp3, .wav, .ogg):
   - `sfx/funny/` : Tiếng cười, boing, bruh...
   - `sfx/shock/` : Vine boom, anime gasp, record scratch...
   - `sfx/fail/`  : Sad violin, windows XP shutdown, fart...
   - `sfx/hype/`  : Airhorn, wow, anime sparkle...

3. `assets/overlays/`:
   - Đặt file `logo.png` (ảnh nền trong suốt) vào đây để AI tự đóng logo watermark kênh VTuber lên góc video.

4. `assets/intro_outro/`:
   - Đặt file `intro.mp4` và/hoặc `outro.mp4` vào đây để AI tự ghép đầu và cuối cho các **Video Dài 16:9** đăng YouTube & Facebook.
