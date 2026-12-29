# Tuần 4: Chạy chính thức, báo cáo tổng kết, video demo và dọn lab

Nhóm thực hiện (`Owner`): `24110226-24110195` (Phạm Quốc Huy `24110226` · Phan Tiến Đạt `24110195`)  
Vùng triển khai: `us-east-1` (US East - N. Virginia) · Tag dự án: `Project=basic-chaos-engineering`

## Mục tiêu tuần 4

- Áp dụng cải tiến từ bài học Tuần 3: hạ `HealthCheckIntervalSeconds` của ALB Target Group từ `15s` xuống `5s` (`HealthCheckTimeoutSeconds = 4s`, `UnhealthyThresholdCount = 2`) để rút ngắn cửa sổ phát hiện target lỗi ở Kịch bản `01–02`.
- Chạy chính thức trọn bộ 5 kịch bản Chaos Engineering (`01–05`), xuất CSV, chụp CloudWatch Dashboard theo chuẩn đặt tên `EXP-0X_YYYYMMDD-HHMMSSZ_dashboard.png` và lưu đầy đủ log ASG/SSM/RDS Events.
- Hoàn thiện báo cáo tổng kết (sơ đồ kiến trúc, bảng giả thuyết–kết quả–bài học, giới hạn thí nghiệm, chi phí cuối đợt và phụ lục khai báo AI).
- Quay video demo tối đa 10 phút (~9 phút theo kịch bản trong [KE-HOACH.md](KE-HOACH.md)), dọn sạch toàn bộ tài nguyên AWS Learner Lab và lưu ảnh kiểm kê sau dọn.

## Cấu trúc thư mục tuần 4

```text
tuan-04/
├── README.md                  # Trang tổng quan tuần 4
├── KE-HOACH.md                # Phân công công việc, quy trình chốt kết quả và kịch bản video
├── TRIEN-KHAI.md              # Hướng dẫn chạy chính thức, chuẩn đặt tên minh chứng & dọn lab
├── MAU-KET-QUA.md             # Mẫu tổng hợp 5 thí nghiệm, phiên chạy và chi phí cuối đợt
├── ha-tang/                   # CloudFormation 1-click Tuần 4 (tinh chỉnh ALB health check 5s/4s/2)
├── ket-qua/                   # CSV baseline, CSV chạy chính thức 01–05 và log Lambda/SSM/RDS
├── minh-chung/                # Ảnh CloudWatch Dashboard, ASG/RDS/SSM, chi phí và kiểm kê sau dọn
├── bao-cao/                   # Báo cáo tổng kết cuối đợt (BAO-CAO-TONG-KET.md) & sơ đồ cập nhật
└── demo/                      # Kịch bản quay video demo ~9 phút (KICH-BAN-VIDEO.md)
```

## Danh mục tài liệu & hiện vật

| Nhóm | Đường dẫn | Nội dung |
| --- | --- | --- |
| Kế hoạch | [KE-HOACH.md](KE-HOACH.md) | Phân công nhiệm vụ (`Huy: 8h`, `Đạt: 8h`), quy trình 5 bước chốt kết quả, kịch bản video ~9 phút và checklist gói nộp. |
| Vận hành & Dọn lab | [TRIEN-KHAI.md](TRIEN-KHAI.md) | Quy trình Preflight, chạy chính thức 5 kịch bản (tái sử dụng script Tuần 3), chuẩn đặt tên ảnh và thứ tự dọn lab. |
| Hạ tầng IaC | [ha-tang/full-stack.yaml](ha-tang/full-stack.yaml) | Template CloudFormation 1-click Tuần 4 đã tinh chỉnh ALB Target Group health check (`5s` interval / `4s` timeout / `2` threshold). |
| Mẫu kết quả & chi phí | [MAU-KET-QUA.md](MAU-KET-QUA.md) | Bảng tổng hợp 5 kịch bản, mẫu ghi chi tiết từng phiên chạy và bảng kiểm kê chi phí cuối đợt. |
| Kết quả đo chính thức | [ket-qua/](ket-qua/) | Dữ liệu CSV baseline và dữ liệu đo chính thức 5 kịch bản `01–05` kèm log quản trị. |
| Minh chứng Console | [minh-chung/](minh-chung/) | Ảnh AWS Console/CloudWatch (có Account ID, Region, thời gian), ảnh ngân sách và kiểm kê sau dọn. |
| Báo cáo & Sơ đồ | [bao-cao/BAO-CAO-TONG-KET.md](bao-cao/BAO-CAO-TONG-KET.md) | Khung báo cáo tổng kết cuối đợt, so sánh Tuần 3 vs Tuần 4, giới hạn thí nghiệm và phụ lục công khai AI. |
| Video Demo | [demo/KICH-BAN-VIDEO.md](demo/KICH-BAN-VIDEO.md) | Kịch bản trình bày ~9 phút (5 phân đoạn), checklist bảo mật trước khi quay và chỗ lưu link video. |
