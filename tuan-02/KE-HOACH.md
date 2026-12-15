# Tuần 2 — Triển khai và kiểm tra từng thành phần

[Hướng dẫn triển khai Learner Lab](TRIEN-KHAI.md) · [Ứng dụng Flask](web/app.py) · [Script Launch Template](user-data.sh)

| Người | Công việc | Giờ |
| --- | --- | ---: |
| SV A | Viết ứng dụng và bootstrap trong Launch Template. Tạo ALB, target group và ASG đa AZ. | 5 |
| SV A | Kiểm tra health check, phân phối request, bootstrap lúc thay máy và SSM Agent. | 3 |
| SV B | Tạo RDS Multi-AZ kiểu DB instance, DB subnet group, dữ liệu thử và kết nối ứng dụng. | 5 |
| SV B | Kiểm tra DB read/write, sao lưu dữ liệu mẫu, cấu hình Lambda với LabRole và chạy kiểm tra gọi thử. | 3 |

## Cấu hình và kiểm tra

1. Dùng ASG min/desired/max dự kiến `2/2/3`, xác minh có một EC2 khỏe ở mỗi AZ trước thí nghiệm. Bật ELB health checks cho ASG để ASG có thể thay EC2 khi dịch vụ ứng dụng hỏng. Đặt grace period theo thời gian bootstrap đo được.
2. Tạo `/health` cho target group để kiểm tra tiến trình ứng dụng. Tạo endpoint truy vấn DB riêng để đo độ trễ và lỗi DB. Đặt deadline cho truy vấn và log thời lượng, mã HTTP, instance ID hoặc AZ.
3. Kiểm tra truy cập ứng dụng qua ALB, trạng thái target, phân bố AZ và ASG Activity. Đăng ký một vé thử qua web rồi tra cứu lại bằng mã đăng ký.
4. Xác nhận RDS báo Multi-AZ và private. Truyền thông tin kết nối qua cơ chế cấu hình bảo mật được lab cho phép. Không nhúng mật khẩu vào Git, user data hoặc log.
5. Xác nhận cả hai EC2 hiện `Online` trong SSM. Chạy lệnh chỉ đọc qua Run Command và thử invoke Lambda ở chế độ chỉ kiểm tra mục tiêu.

## Phạm vi web Végo

Dùng Flask, HTML render từ server và JavaScript cho tương tác. Khách tìm theo tên, lọc thể loại, chọn một hoặc nhiều hạng vé theo số lượng hoặc chọn ghế trên ảnh sơ đồ. Mỗi đơn có tối đa tám vé, giữ tối đa năm phút và nhận mã tra cứu sau khi xác nhận demo bằng dữ liệu giả.

Người tổ chức cấu hình thông tin sự kiện, giá, sức chứa và câu hỏi riêng qua trang quản trị nội bộ. Với sự kiện có chỗ ngồi, tải ảnh PNG/JPEG, khoanh khu, nhận diện tâm ghế bằng OpenCV rồi hiệu chỉnh nhãn và vị trí trước khi mở bán.

| Đường dẫn | Hành vi |
| --- | --- |
| `GET /` | Hiển thị danh sách, tìm kiếm và lọc theo thể loại. |
| `GET /events/<id>` | Hiển thị thông tin, hạng vé hoặc sơ đồ chọn ghế. |
| `GET /events/<id>/availability` | Đọc số lượng hoặc trạng thái ghế từ PostgreSQL. |
| `POST /events/<id>/holds` | Tạm giữ lựa chọn với giá do máy chủ tính. |
| `DELETE /events/<id>/holds/<token>` | Trả chỗ khi khách chọn lại vé. |
| `POST /events/<id>/registrations` | Xác nhận đơn đang giữ và trả mã tra cứu sau khi commit. |
| `GET /confirmation/<code>` | Hiển thị sự kiện, hạng vé, số lượng hoặc vị trí ghế và tổng tiền. |
| `GET /health` | Kiểm tra tiến trình HTTP cho ALB, không truy vấn DB. |
| `GET /db` | Thực hiện truy vấn đọc một sự kiện mẫu với timeout để đo khả năng phục vụ của RDS. |

- Lưu sự kiện, lượt giữ và đơn trong PostgreSQL để cả hai EC2 dùng chung dữ liệu. Giao dịch khóa bản ghi sự kiện trước khi kiểm tồn kho và ghi giữ chỗ hoặc xác nhận đơn.
- Dùng token giữ chỗ cũng làm mã yêu cầu xác nhận. Nếu người dùng gửi lại cùng nội dung sau khi mất phản hồi, trả mã vé đã lưu. Trả HTTP 409 khi ghế hoặc số lượng vừa thay đổi, hoặc khi lượt giữ hết hạn.
- Khi DB quá thời gian chờ hoặc tạm ngắt kết nối, trả HTTP 503 với thông báo thử lại. Log mã HTTP, độ trễ, mã request và instance ID hoặc AZ. Không đưa tên, email hay chuỗi kết nối vào log.

## Xong tuần khi

Có web truy cập được qua ALB và hai target khỏe ở hai AZ. Đặt thành công vé theo số lượng và theo ghế qua RDS, tra cứu mã mới và kiểm tra hai yêu cầu tranh một ghế. Lưu bằng chứng EC2/Lambda/SSM hoạt động, mã nguồn và hướng dẫn tái tạo, sau đó dọn tài nguyên cuối phiên.

Tham khảo [AWS về gắn ALB vào ASG và bật ELB health checks](https://docs.aws.amazon.com/autoscaling/ec2/userguide/attach-load-balancer-asg.html).
