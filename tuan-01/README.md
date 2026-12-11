# Tuần 1: Kiến trúc, nền tảng mạng, kiểm quyền và gắn tag

Nhóm thực hiện (`Owner`): `24110226-24110195` (Phạm Quốc Huy `24110226` · Phan Tiến Đạt `24110195`)  
Vùng triển khai: `us-east-1` (US East - N. Virginia) · Tag dự án: `Project=basic-chaos-engineering`

## Cấu trúc thư mục tuần 1

```text
tuan-01/
├── README.md                  # Trang tổng quan tuần 1
├── tai-lieu/                  # Tài liệu kế hoạch & hồ sơ triển khai thực tế
│   ├── KE-HOACH.md
│   └── TRIEN-KHAI.md
├── kien-truc/                 # Sơ đồ kiến trúc tổng thể (draw.io & PNG)
│   ├── KIEN-TRUC.drawio
│   └── KIEN-TRUC.png
├── ha-tang/                   # Mã hạ tầng CloudFormation (IaC)
│   └── network.yaml
└── minh-chung/                # 20 ảnh chụp AWS Console phiên chạy 10/12/2026
```

## Danh mục tài liệu & hiện vật

| Nhóm | Đường dẫn | Nội dung |
| --- | --- | --- |
| Tài liệu | [tai-lieu/KE-HOACH.md](tai-lieu/KE-HOACH.md) | Phân công công việc tuần 1, thiết kế kiến trúc 2 AZ và định hướng 5 kịch bản thí nghiệm chịu lỗi. |
| Tài liệu | [tai-lieu/TRIEN-KHAI.md](tai-lieu/TRIEN-KHAI.md) | Hồ sơ triển khai thực tế trên AWS Learner Lab (`Account ID: 7908-8178-9221`), bảng Outputs, bảng kiểm quyền, lưu ý tuần 2 và minh chứng dọn tài nguyên. |
| Hạ tầng (IaC) | [ha-tang/network.yaml](ha-tang/network.yaml) | Template CloudFormation khởi tạo VPC `10.42.0.0/16`, 4 subnet, 2 route table, Internet Gateway, 3 security group và RDS DB subnet group. |
| Kiến trúc | [kien-truc/KIEN-TRUC.png](kien-truc/KIEN-TRUC.png) · [KIEN-TRUC.drawio](kien-truc/KIEN-TRUC.drawio) | Sơ đồ kiến trúc tổng thể 2 AZ vẽ bằng draw.io. |
| Minh chứng | [minh-chung/](minh-chung/) | Trọn bộ 20 ảnh chụp màn hình AWS Console từ phiên triển khai, kiểm chứng và xóa stack ngày `10/12/2026`. |

## Sơ đồ kiến trúc tổng thể

![Sơ đồ kiến trúc Basic Chaos Engineering](kien-truc/KIEN-TRUC.png)
