# Tuần 1: Kiến trúc, nền tảng mạng, kiểm quyền và gắn tag

Nhóm thực hiện (`Owner`): `24110226-24110195` (Phạm Quốc Huy `24110226` · Phan Tiến Đạt `24110195`)  
Vùng triển khai: `us-east-1` (US East - N. Virginia) · Tag dự án: `Project=basic-chaos-engineering`

## Tài liệu trong thư mục

- [KE-HOACH.md](KE-HOACH.md): Phân công công việc tuần 1, thiết kế kiến trúc 2 AZ và định hướng 5 kịch bản thí nghiệm chịu lỗi.
- [TRIEN-KHAI.md](TRIEN-KHAI.md): Hồ sơ triển khai thực tế trên AWS Learner Lab (`Account ID: 7908-8178-9221`), bảng Outputs, bảng kiểm quyền, lưu ý cấu hình tuần 2 và minh chứng dọn tài nguyên.
- [network.yaml](network.yaml): Template CloudFormation khởi tạo VPC `10.42.0.0/16`, 4 subnet, 2 route table, Internet Gateway, 3 security group và RDS DB subnet group.
- [KIEN-TRUC.png](KIEN-TRUC.png) và [KIEN-TRUC.drawio](KIEN-TRUC.drawio): Sơ đồ kiến trúc tổng thể vẽ bằng draw.io.
- [minh-chung/](minh-chung/): Bộ ảnh chụp màn hình AWS Console từ phiên chạy và kiểm chứng ngày `10/12/2026`.

![Sơ đồ kiến trúc Basic Chaos Engineering](KIEN-TRUC.png)
