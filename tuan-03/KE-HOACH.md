# Tuần 3 — Tích hợp, CloudWatch và thí nghiệm

| Người | Công việc | Giờ |
| --- | --- | ---: |
| Phạm Quốc Huy (`24110226`) | Tạo script đo HTTP và CloudWatch Dashboard. Chuẩn hóa triển khai ALB/ASG bằng script hoặc IaC nếu lab hỗ trợ. | 4 |
| Phạm Quốc Huy (`24110226`) | Viết và chạy thử các kịch bản 01–03. Kiểm tra điều kiện dừng và phục hồi. | 4 |
| Phan Tiến Đạt (`24110195`) | Kiểm tra security group và quyền dùng role. Viết xử lý Lambda, lệnh SSM và rollback cho kịch bản 04–05. | 4 |
| Phan Tiến Đạt (`24110195`) | Chạy thử 04–05, đối chiếu thời gian với RDS Events, log ứng dụng và dashboard. | 4 |

## Dashboard và phương pháp đo

- ALB: `RequestCount`, `HealthyHostCount`, `UnHealthyHostCount`, ELB/target 5xx và `TargetResponseTime` p95. Hiển thị target theo AZ khi số liệu hỗ trợ.
- ASG/EC2: bật group metrics, theo dõi `GroupInServiceInstances`, `GroupDesiredCapacity` và EC2 `CPUUtilization`.
- RDS: `DatabaseConnections`, `CPUUtilization`, `ReadLatency` và `WriteLatency`. Đối chiếu RDS Events cho failover. Theo dõi thời lượng truy vấn ở log ứng dụng để phát hiện độ trễ của truy vấn thử.
- Lambda/SSM: ghi run ID, thời điểm UTC, kịch bản, mục tiêu, trạng thái lệnh và kết quả phục hồi. Dùng CloudWatch Logs và lưu ID lệnh SSM để đối chiếu.
- Từ máy đo gọi cả `/health` và `/db` theo nhịp cố định, ví dụ 1 request/giây cho mỗi endpoint. Ghi CSV với thời gian, mã HTTP hoặc timeout và độ trễ. Lấy baseline 5 phút, đo liên tục lúc chèn lỗi và tiếp tục ít nhất 5 phút sau khi ổn định. Nhật ký máy đo giúp nhận ra gián đoạn ngắn giữa các điểm CloudWatch.
- Tỷ lệ thành công = HTTP 2xx chia cho tổng request đã thực hiện, kể cả timeout. Thời gian phục hồi tính từ lúc kích hoạt đến request đầu tiên của chuỗi 10 request liên tiếp thành công ở endpoint bị ảnh hưởng. Ghi riêng thời gian ASG trở về đủ hai target khỏe.

## Năm kịch bản

Ngưỡng dưới đây dùng để lập kế hoạch. Nhóm có thể chốt lại ngưỡng sau khi đo baseline và trước lần chạy chính thức.

| ID | Chèn lỗi và phạm vi | Giả thuyết và tiêu chí đạt | Phục hồi và bằng chứng |
| --- | --- | --- | --- |
| 01 | Lambda gọi EC2 StopInstances cho một EC2 thuộc ASG. | Target còn lại nhận lưu lượng. Endpoint DB đạt ≥99% thành công trong 5 phút tính từ lúc chèn lỗi. ASG trở lại đủ 2 target khỏe trong 5 phút. | Theo dõi ASG thay máy, lấy Activity, trạng thái target và CSV. |
| 02 | Qua SSM, dừng dịch vụ ứng dụng trên một EC2, giữ máy chạy. | ALB loại target lỗi, ASG dùng ELB health check để thay máy trong 5 phút. Endpoint DB đạt ≥99% thành công trong cửa sổ 5 phút. | Khởi động lại dịch vụ khi cần hủy. Lưu SSM command ID, target health và ASG Activity. |
| 03 | Mô phỏng mất tầng ứng dụng ở một AZ. Dùng API ASG đưa các EC2 đúng AZ vào Standby, giảm desired tạm thời. Hạ min tạm từ 2 xuống 1 nếu cấu hình yêu cầu. Giữ một target ở AZ kia và tiêm lỗi trong 2 phút. | Endpoint DB đạt ≥99% trong 2 phút sau khi target AZ thử nghiệm rời nhóm nhận lưu lượng. Ghi riêng ảnh hưởng trong lúc drain. | Thoát Standby, khôi phục min/desired theo cấu hình ban đầu và chờ cân bằng hai AZ. Lưu trạng thái target theo AZ và đo lường. |
| 04 | Lambda gọi RDS RebootDBInstance với ForceFailover trên DB thử nghiệm Multi-AZ. | Endpoint DB phục hồi trong 180 giây và tra cứu được mã vé đã xác nhận trước thử nghiệm. `/health` vẫn trả lời qua ALB. | Sau khi RDS available, tra cứu vé cũ, tạo vé mới và gửi lại cùng yêu cầu để kiểm tra không có vé trùng. Đối chiếu RDS Events với CSV. |
| 05 | Qua SSM, bật chế độ truy vấn chậm có TTL trên một EC2. Ví dụ PostgreSQL chạy `pg_sleep(2)` trên kết nối thử cho endpoint DB và dùng statement timeout ngắn hơn để kiểm tra xử lý timeout. | Endpoint DB trên EC2 bị tác động trả lỗi được kiểm soát hoặc hết hạn theo deadline, với log nhận diện được lỗi. `/health` và endpoint DB trên EC2 còn lại vẫn khỏe. | Tắt chế độ thử hoặc đợi TTL và xác nhận p95 phục hồi. Ghi latency ứng dụng, lỗi theo instance và thời điểm rollback. |

Mỗi lần chạy xác minh Account ID, Region, Project/Owner, tài nguyên đích và trạng thái ổn định. Chạy từng lỗi theo yêu cầu thủ công. Với kịch bản thay đổi cấu hình, lưu trạng thái gốc và đặt thời hạn phục hồi. Dừng các bước chèn lỗi khi mất toàn bộ target khỏe hoặc vượt thời gian phục hồi đã chốt. Với RDS đã bắt đầu failover, theo dõi tiến trình và giữ nguyên các thao tác chèn lỗi khác cho đến khi DB ổn định.

## Xong tuần khi

Có dashboard nhìn được các chỉ số phù hợp, code Lambda/SSM do nhóm kiểm tra, CSV baseline và log chạy thử. Lưu định nghĩa dashboard, script và tài liệu rollback trong Git. Đánh dấu trường hợp cần chỉnh trước tuần 4.

Tham khảo [AWS về ASG Standby](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-enter-exit-standby.html) và [AWS về RDS Multi-AZ failover](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.MultiAZ.Failover.html).
