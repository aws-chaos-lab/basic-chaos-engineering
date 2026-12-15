# Tuần 2 — Triển khai và kiểm tra từng thành phần

[Hướng dẫn triển khai Learner Lab](TRIEN-KHAI.md) · [Ứng dụng Flask](web/app.py) · [Script Launch Template](user-data.sh) · [Lambda kiểm tra mục tiêu](lambda_check_targets.py)

| Người | Công việc | Giờ |
| --- | --- | ---: |
| Phạm Quốc Huy (`24110226`) | Viết ứng dụng và bootstrap trong Launch Template. Tạo ALB, target group và ASG đa AZ. | 5 |
| Phạm Quốc Huy (`24110226`) | Kiểm tra health check, phân phối request, bootstrap lúc thay máy và SSM Agent. | 3 |
| Phan Tiến Đạt (`24110195`) | Tạo RDS Multi-AZ kiểu DB instance, DB subnet group, dữ liệu thử và kết nối ứng dụng. | 5 |
| Phan Tiến Đạt (`24110195`) | Kiểm tra DB read/write, sao lưu dữ liệu mẫu, cấu hình Lambda với LabRole và chạy kiểm tra gọi thử. | 3 |

## Cấu hình và kiểm tra

1. Dùng ASG min/desired/max dự kiến `2/2/3`, xác minh có một EC2 khỏe ở mỗi AZ trước thí nghiệm. Bật ELB health checks cho ASG để ASG có thể thay EC2 khi dịch vụ ứng dụng hỏng. Đặt grace period theo thời gian bootstrap đo được.
2. Tạo `/health` cho target group để kiểm tra tiến trình ứng dụng. Tạo endpoint truy vấn DB riêng để đo độ trễ và lỗi DB. Đặt deadline cho truy vấn và log thời lượng, mã HTTP, instance ID hoặc AZ.
3. Kiểm tra truy cập ứng dụng qua ALB, trạng thái target, phân bố AZ và ASG Activity. Đăng ký một vé thử qua web rồi tra cứu lại bằng mã đăng ký.
4. Xác nhận RDS báo Multi-AZ và private. Truyền thông tin kết nối qua cơ chế cấu hình bảo mật được lab cho phép. Không nhúng mật khẩu vào Git, user data hoặc log.
5. Xác nhận cả hai EC2 hiện `Online` trong SSM. Chạy lệnh chỉ đọc qua Run Command và thử invoke Lambda ở chế độ chỉ kiểm tra mục tiêu.

## Phạm vi web Végo

Dùng Flask, HTML render từ server và JavaScript cho tương tác. Khách tìm theo tên, lọc ngày, thể loại và tình trạng vé, sau đó chọn suất và hạng vé theo số lượng hoặc vị trí ghế. Mỗi đơn có tối đa tám vé và giữ tối đa năm phút. Vé có giá đi qua bước mô phỏng thanh toán. Mỗi vé đã xác nhận có QR vào cửa và cả đơn dùng chung một mã tra cứu.

Người tổ chức cấu hình câu hỏi theo sự kiện, cùng thời gian bán, giá, sức chứa và ghế bị chặn theo từng suất. Với sự kiện có chỗ ngồi, tải ảnh PNG/JPEG, khoanh khu, nhận diện tâm ghế bằng OpenCV rồi hiệu chỉnh vị trí, số ghế, hạng và lối đi trước khi mở bán. Người tổ chức tìm, hủy đơn và xuất CSV. Nhân viên dùng quyền soát vé để quét QR hoặc nhập mã.

| Đường dẫn | Hành vi |
| --- | --- |
| `GET /` | Hiển thị danh sách, tìm kiếm và lọc theo thể loại. |
| `GET /events/<id>?session=<id>` | Hiển thị suất, hạng vé hoặc sơ đồ chọn ghế. |
| `GET /events/<id>/availability?session=<id>` | Đọc số lượng hoặc trạng thái ghế theo suất từ PostgreSQL. |
| `POST /events/<id>/holds` | Tạm giữ lựa chọn với giá do máy chủ tính. |
| `DELETE /events/<id>/holds/<token>` | Trả chỗ khi khách chọn lại vé. |
| `POST /events/<id>/registrations` | Xác nhận đơn đang giữ và trả mã tra cứu sau khi commit. |
| `GET /confirmation/<code>` | Hiển thị trạng thái đơn, suất, vị trí, tổng tiền và vé QR. |
| `POST /admin/check-in` | Xác nhận vé thuộc suất được chọn và chỉ ghi nhận một lần. |
| `GET /health` | Kiểm tra tiến trình HTTP cho ALB, không truy vấn DB. |
| `GET /db` | Thực hiện truy vấn đọc một sự kiện mẫu với timeout để đo khả năng phục vụ của RDS. |

- Lưu sự kiện, suất, lượt giữ, đơn và vé trong PostgreSQL để cả hai EC2 dùng chung dữ liệu. Giao dịch khóa bản ghi suất trước khi ghi giữ chỗ, xác nhận, hủy hoặc soát vé.
- Dùng token giữ chỗ cũng làm mã yêu cầu xác nhận. Nếu người dùng gửi lại cùng nội dung sau khi mất phản hồi, trả mã vé đã lưu. Trả HTTP 409 khi ghế hoặc số lượng vừa thay đổi, hoặc khi lượt giữ hết hạn.
- Khi DB quá thời gian chờ hoặc tạm ngắt kết nối, trả HTTP 503 với thông báo thử lại. Log mã HTTP, độ trễ, mã request và instance ID hoặc AZ. Không đưa tên, email hay chuỗi kết nối vào log.

## Xong tuần khi

Có web truy cập được qua ALB và hai target khỏe ở hai AZ. Đặt thành công vé theo số lượng và theo ghế, thử cùng vị trí ở hai suất rồi thử tranh cùng ghế trong một suất. Soát một vé hai lần, hủy đơn chưa soát và kiểm tra CSV. Tra cứu lại mã sau khi ASG thay một EC2. Lưu bằng chứng EC2/Lambda/SSM và dọn tài nguyên cuối phiên.

Tham khảo [AWS về gắn ALB vào ASG và bật ELB health checks](https://docs.aws.amazon.com/autoscaling/ec2/userguide/attach-load-balancer-asg.html).
