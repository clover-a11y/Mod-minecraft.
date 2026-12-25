# Lite Fresh: modpack dựng từ đầu

Gói này không dùng file .jar hay config nào của modpack cũ. Mỗi lần chạy, `build_pack.py` hỏi Modrinth bản mới nhất của từng mod cho Minecraft 26.1.2 (Fabric), tự thêm thư viện cần thiết theo dữ liệu thật của Modrinth, rồi xuất file `.mrpack`.

## Dùng bằng GitHub Actions
1. Tạo repo mới trên GitHub, đưa toàn bộ các file này vào (giữ nguyên cấu trúc thư mục, kể cả `.github/workflows/build.yml`).
2. Vào tab Actions, chọn "Build modpack", bấm Run workflow, để `max_tier` là 4.
3. Khi chạy xong, tải artifact `modpack`. Trong đó có file `.mrpack` và `BUILD_REPORT.md` (liệt kê từng mod, phiên bản, và cảnh báo).
4. Import file `.mrpack` vào launcher.

Nếu workflow báo lỗi, nội dung lỗi nói rõ mod nào không có bản cho 26.1.2 hoặc hai mod nào xung đột.

## Dò lỗi loading screen
Chạy lần lượt `max_tier` = 1, 2, 3, 4 và thử từng gói. Tier đầu tiên làm loading screen hỏng cho biết nhóm mod nghi ngờ.

| Tier | Mod |
|---|---|
| 1 | Fabric API, Sodium, Lithium, FerriteCore, ModernFix |
| 2 | Entity Culling, More Culling |
| 3 | ImmediatelyFast, ScalableLux, Sodium Extra |
| 4 | Iris, Mod Menu |

Nếu tier 1 đã hỏng thì lỗi nằm ở launcher, driver hoặc renderer chứ không phải do mod phụ.

## Thêm hoặc bớt mod
Sửa danh sách `mods` trong `pack.json`. `slug` là phần cuối của đường dẫn trên Modrinth (ví dụ `modrinth.com/mod/sodium` có slug `sodium`). Không cần thêm thư viện, script tự thêm.

Config riêng cho từng mod đặt trong `overrides/by-mod/<slug>/...`, chỉ được đóng gói khi mod đó có mặt. File chung đặt trong `overrides/common/`. Hiện chỉ có config ModernFix. Các mod còn lại tự sinh config mặc định ở lần chạy đầu, và tôi cố ý không ghi đè.

## Cài đặt gợi ý trong game
Render distance 8 đến 10, simulation distance 5, biome blend 1, mipmap 2, particles Decreased, entity distance 75%, tắt entity shadows, mây Fast hoặc tắt.

## Không cần GitHub
Tạo instance Fabric 26.1.2 trong launcher rồi thêm tay các mod theo bảng tier ở trên.

## Test
`python3 tests/test_build.py` chạy bộ build với một Modrinth API giả (không cần mạng).
