# Tuần 4 — Chạy chính thức, báo cáo, demo và dọn lab

| Người | Công việc | Giờ |
| --- | --- | ---: |
| Phạm Quốc Huy (`24110226`) | Chạy chính thức 01–03, xuất CSV, chụp CloudWatch và thu nhật ký ASG. | 4 |
| Phạm Quốc Huy (`24110226`) | Đối chiếu năm kết quả, hoàn thiện sơ đồ và báo cáo, rà lại Git. | 4 |
| Phan Tiến Đạt (`24110195`) | Chạy chính thức 04–05, xác minh dữ liệu, tổng hợp ảnh và sự kiện RDS. | 3 |
| Phan Tiến Đạt (`24110195`) | Quay demo, kiểm kê chi phí, dọn AWS, ghi số dư tài nguyên và bổ sung phụ lục AI. | 5 |

## Quy trình chốt kết quả

1. Tái tạo stack, kiểm tra tag và quota, ghi commit, cấu hình ASG/RDS và thời điểm baseline.
2. Chạy từng thí nghiệm, chờ ổn định trước kịch bản tiếp theo. Với mỗi lần chạy, lưu ảnh CloudWatch ở cửa sổ thời gian tương ứng, log máy đo, log quản trị và trạng thái sau phục hồi. Ghi cả lần không đạt hoặc timeout.
3. Điền [mẫu báo cáo kết quả](MAU-KET-QUA.md). Nêu giả thuyết nào đạt, gián đoạn quan sát được, giới hạn của mô phỏng mất AZ tầng ứng dụng và nguyên nhân nếu kết quả khác kỳ vọng.
4. Trước khi xóa tài nguyên, xuất log và dashboard, lưu ảnh Account ID/Region/thời gian và thu số liệu chi phí. Có thể xem xét cỡ EC2, thời gian chạy RDS và dung lượng lưu log dựa trên kết quả thu được.
5. Gỡ ASG trước để tránh tạo lại EC2, sau đó kiểm tra ALB/target group, RDS và snapshot, EC2/EBS, Lambda, log/dashboard, S3, địa chỉ IP và hạ tầng mạng của đề tài. Chỉ dọn tài nguyên thuộc Project/Owner của nhóm. Ghi ảnh kiểm kê sau dọn và chi phí cuối đợt theo số liệu lab, kèm thời điểm và cách lấy số liệu.

## Kịch bản video, khoảng 9 phút

| Thời lượng | Nội dung |
| --- | --- |
| 0:00–1:00 | Mục tiêu, môi trường Learner Lab, sơ đồ và hai AZ |
| 1:00–2:30 | ALB, ASG, RDS Multi-AZ, SSM và baseline CloudWatch |
| 2:30–5:30 | Minh họa thao tác chạy một thí nghiệm, cách đọc lỗi và xác nhận phục hồi |
| 5:30–8:00 | Điểm qua cả năm kết quả và bài học từ số liệu thật |
| 8:00–9:00 | Chi phí, dọn lab và các phần dùng AI |

## Gói nộp

- Link Git có ứng dụng, mã Lambda và script SSM tự viết, template hoặc cấu hình tái tạo, hướng dẫn triển khai và phục hồi.
- Báo cáo có sơ đồ, bảng giả thuyết–kết quả–bài học cho ít nhất năm thí nghiệm, giới hạn, chi phí và công khai phần AI hỗ trợ.
- Ảnh Console/CLI và Dashboard trong các lần chạy. Ví dụ tên file theo mẫu `EXP-03_YYYYMMDD-HHMMSSZ_dashboard.png`.
- Video tối đa 10 phút và worklog từng sinh viên đủ bốn tuần, ít nhất 8 giờ mỗi tuần.
