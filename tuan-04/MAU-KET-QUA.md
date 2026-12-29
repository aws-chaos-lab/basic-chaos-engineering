# Mẫu ghi kết quả và chi phí

## Tổng hợp thí nghiệm

| ID | Giả thuyết và ngưỡng đã chốt | Tỷ lệ 2xx và p95 trước/trong/sau | Thời gian phục hồi | Kết luận và bài học | Minh chứng |
| --- | --- | --- | --- | --- | --- |
| 01 | … | … | … | … | … |
| 02 | … | … | … | … | … |
| 03 | … | … | … | … | … |
| 04 | … | … | … | … | … |
| 05 | … | … | … | … | … |

Sao chép mục sau cho mỗi lần chạy, kể cả lần chạy lại.

## Phiên chạy [ID / Run ID]

- Người thực hiện, thời điểm UTC, Region, Account ID và Git commit.
- Mục tiêu, AZ, trạng thái trước khi chạy và cấu hình đã kiểm tra.
- Giả thuyết, ngưỡng đạt, cách chèn lỗi và điều kiện dừng.
- Timeline gồm bắt đầu baseline, chèn lỗi, triệu chứng, phục hồi và kết thúc quan sát.
- Số request, 2xx, 5xx, timeout, p95, target khỏe và kiểm tra dữ liệu nếu có.
- Kết luận đạt/chưa đạt, bài học và ảnh/log/CSV liên quan.

## Chi phí cuối đợt

| Dịch vụ | Nguồn số liệu và kỳ đo | Chi phí | Ghi chú |
| --- | --- | ---: | --- |
| EC2 và EBS | … | … | … |
| ALB | … | … | … |
| RDS và snapshot | … | … | … |
| CloudWatch, Lambda, S3 và tài nguyên khác | … | … | … |
| Tổng chi phí | … | … | … |

Ghi rõ đơn vị tiền, thời điểm lấy số liệu và khoản nào là ước tính nếu lab chỉ hiển thị số liệu tổng hợp. Đính kèm ảnh ngân sách hoặc nguồn số liệu và ảnh kiểm kê tài nguyên còn lại.
