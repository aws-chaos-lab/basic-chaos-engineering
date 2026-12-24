# Tuần 3: Tích hợp, CloudWatch Dashboard và 5 kịch bản Chaos Engineering

Nhóm thực hiện (`Owner`): `24110226-24110195` (Phạm Quốc Huy `24110226` · Phan Tiến Đạt `24110195`)  
Vùng triển khai: `us-east-1` (US East - N. Virginia) · Tag dự án: `Project=basic-chaos-engineering`

## Cấu trúc thư mục tuần 3

```text
tuan-03/
├── README.md                  # Trang tổng quan tuần 3
├── KE-HOACH.md                # Phân công công việc, chỉ số đo và 5 kịch bản tiêm lỗi
├── TRIEN-KHAI.md              # Hướng dẫn chạy thử, quy trình an toàn và rollback
├── ha-tang/                   # CloudFormation gộp toàn bộ hạ tầng (VPC, RDS Multi-AZ, ALB, ASG)
├── dashboard/                 # Định nghĩa JSON CloudWatch Dashboard (ALB, ASG, EC2, RDS)
├── scripts/                   # Script đo HTTP CSV, Lambda và lệnh SSM cho 5 kịch bản
├── ket-qua/                   # CSV baseline 5 phút và log/kết quả chạy thử từng kịch bản
└── minh-chung/                # Ảnh chụp AWS Console (Account ID, Region, thời gian) & log
```

## Danh mục tài liệu & hiện vật

| Nhóm | Đường dẫn | Nội dung |
| --- | --- | --- |
| Kế hoạch | [KE-HOACH.md](KE-HOACH.md) | Phân công nhiệm vụ, chỉ số CloudWatch, công thức đo baseline/phục hồi và tiêu chí 5 kịch bản `01–05`. |
| Vận hành & Rollback | [TRIEN-KHAI.md](TRIEN-KHAI.md) | Checklist đầu phiên, quy trình chạy baseline, quy trình tiêm lỗi + rollback và dọn tài nguyên. |
| Hạ tầng IaC | [ha-tang/full-stack.yaml](ha-tang/full-stack.yaml) | Template CloudFormation gộp 1-click: VPC 2 AZ, 3 tầng SG, RDS PostgreSQL Multi-AZ private, ALB + TG, Launch Template (`v1.1.1`) và ASG `2/2/3` có sẵn Group Metrics. |
| Dashboard | [dashboard/](dashboard/) | Định nghĩa JSON của CloudWatch Dashboard phục vụ giám sát trực tiếp trong lúc chạy thí nghiệm. |
| Scripts | [scripts/](scripts/) | Script đo `/health` & `/db` xuất CSV, hàm Lambda và script/lệnh SSM cho các kịch bản `01–05`. |
| Kết quả đo | [ket-qua/](ket-qua/) | Dữ liệu CSV baseline 5 phút và dữ liệu đo thực tế từng kịch bản chạy thử. |
| Minh chứng | [minh-chung/](minh-chung/) | Ảnh chụp CloudWatch Dashboard, RDS Events, ASG Activity, SSM Run Command và ngân sách Learner Lab. |
