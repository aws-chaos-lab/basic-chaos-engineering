# Worklog cá nhân theo tuần

Nhóm (`Owner`): `24110226-24110195`  
Thành viên 1: Phạm Quốc Huy (`24110226`)  
Thành viên 2: Phan Tiến Đạt (`24110195`)

| Tuần | Ngày | SV | Vai trò | Công việc đã làm | Giờ thực tế | Commit hoặc minh chứng | AI hỗ trợ |
| --- | --- | --- | --- | --- | ---: | --- | --- |
| 1 | 08/12/2026 | Phạm Quốc Huy (`24110226`) | Hạ tầng mạng & IaC | Tìm hiểu mô hình VPC 2 AZ trên `us-east-1`, phân chia dải CIDR cho 4 subnet (`PublicA`, `PublicB`, `DbA`, `DbB`), cơ chế bảng định tuyến và chuỗi khóa 3 tầng Security Group không dùng NAT Gateway. | 3.5 | `59e1a00`, `4c69d4b`, [tuan-01/tai-lieu/KE-HOACH.md](tuan-01/tai-lieu/KE-HOACH.md) | AI hỗ trợ giải thích cơ chế stateful của Security Group và so sánh chi phí NAT Gateway với mô hình EC2 public đóng cổng SSH 22. |
| 1 | 08/12/2026 | Phan Tiến Đạt (`24110195`) | Kiến trúc, DB & Kịch bản Chaos | Nghiên cứu cơ chế đồng bộ RDS PostgreSQL Multi-AZ, cách điều khiển máy ảo qua SSM Run Command và Lambda thay thế AWS FIS; phác thảo 5 kịch bản tiêm lỗi cho tuần 3. | 4.0 | `59e1a00`, `9cb4e75`, [tuan-01/tai-lieu/KE-HOACH.md](tuan-01/tai-lieu/KE-HOACH.md) | AI hỗ trợ hệ thống hóa luồng chuyển đổi dự phòng RDS Multi-AZ và gợi ý khung giả thuyết cho 5 kịch bản chịu lỗi. |
| 1 | 10/12/2026 | Phan Tiến Đạt (`24110195`) | Thiết kế sơ đồ & Kiểm quyền Lab | Vẽ sơ đồ kiến trúc trên draw.io với bộ icon AWS chuẩn; kiểm tra quyền `LabRole`, `LabInstanceProfile`, SSM Run Command và rà soát form tạo RDS PostgreSQL Multi-AZ (phát hiện giới hạn storage và lỗi tự tạo `rds-monitoring-role` nếu bật Enhanced Monitoring). | 4.5 | [tuan-01/kien-truc/KIEN-TRUC.drawio](tuan-01/kien-truc/KIEN-TRUC.drawio), [tuan-01/kien-truc/KIEN-TRUC.png](tuan-01/kien-truc/KIEN-TRUC.png), [11a](tuan-01/minh-chung/11a-ec2-lab-instance-profile.png), [11b](tuan-01/minh-chung/11b-lambda-labrole.png), [11c](tuan-01/minh-chung/11c-ssm-run-command.png), [11d](tuan-01/minh-chung/11d-rds-multi-az-preview.png) | AI hỗ trợ rà soát bố cục luồng kết nối trên sơ đồ và đối chiếu các mục mặc định của form RDS với ràng buộc IAM của Learner Lab. |
| 1 | 10/12/2026 | Phạm Quốc Huy (`24110226`) | Triển khai Lab, Kiểm chứng & Dọn dẹp | Sửa rule outbound `AppSecurityGroup` trong `network.yaml` (bổ sung DNS `53`, HTTP `80`, NTP `123`); triển khai stack `basic-chaos-week1-network` trên tài khoản `7908-8178-9221`, kiểm chứng cách ly `db-rt`/`db-sg` và tag `Project`/`Owner`, chụp bộ minh chứng, xóa stack (`DELETE_COMPLETE`, `Used $0 of $50`) và biên tập hồ sơ triển khai. | 5.0 | [tuan-01/ha-tang/network.yaml](tuan-01/ha-tang/network.yaml), [tuan-01/tai-lieu/TRIEN-KHAI.md](tuan-01/tai-lieu/TRIEN-KHAI.md), [01-cfn-create-complete.png](tuan-01/minh-chung/01-cfn-create-complete.png), [12-cfn-delete-complete.png](tuan-01/minh-chung/12-cfn-delete-complete.png) | AI hỗ trợ phát hiện lỗi thiếu DNS/NTP outbound trong bản nháp template ban đầu và biên tập lại bảng tổng hợp Outputs, kết quả kiểm quyền. |
| 2 | … | … | … | … | … | … | … |
| 3 | … | … | … | … | … | … | … |
| 4 | … | … | … | … | … | … | … |

## Tổng hợp theo tuần

| Tuần | Tổng giờ Quốc Huy | Tổng giờ Tiến Đạt | Đầu ra đã hoàn thành | Việc chuyển tuần sau |
| --- | ---: | ---: | --- | --- |
| 1 | 8.5 | 8.5 | Sơ đồ kiến trúc `.drawio`/`.png`; template `network.yaml` đã chạy thật `CREATE_COMPLETE` và dọn sạch `DELETE_COMPLETE` (`$0 / $50`); bảng Outputs thực tế; bảng kiểm quyền `LabRole`/`LabInstanceProfile`/RDS/SSM; trọn bộ 20 ảnh minh chứng. | Dựng lại stack mạng đầu phiên tuần 2; tạo RDS PostgreSQL Multi-AZ (`db.t4g.micro` hoặc `db.t3.micro`, `20 GiB gp3`, tắt Enhanced Monitoring); triển khai ALB, Launch Template + ASG 2 AZ chạy web đăng ký vé trên cổng `8080` và kiểm thử qua SSM. |
| 2 | … | … | … | … |
| 3 | … | … | … | … |
| 4 | … | … | … | … |

### Tuần 2 · 13/12/2026

- AI hỗ trợ nâng cấp web Végo, gồm hạng vé và câu hỏi theo sự kiện, giữ chỗ trong PostgreSQL, mã tra cứu và nhận diện ghế từ sơ đồ 2D có bước duyệt thủ công.
- Đã kiểm thử với PostgreSQL cục bộ, gồm đặt trùng ghế, hết hạn giữ chỗ, gửi lại xác nhận, tra cứu vé cũ và hành vi khi DB gián đoạn. Các bước triển khai lên ALB, ASG, RDS và SSM xem trong [hướng dẫn tuần 2](tuan-02/TRIEN-KHAI.md).
- Đã chạy Chromium với giao diện desktop và điện thoại. Trang quản trị phát hiện 36 ghế trong một khu của ảnh mẫu, cho chỉnh số ghế, thêm câu hỏi rồi mở và đóng đặt vé.

### Tuần 2 · Hoàn thiện web Végo

- AI hỗ trợ tách suất và tồn kho, nâng dữ liệu vé cũ, phát QR theo từng vé, bổ sung thanh toán mô phỏng, soát vé, hủy đơn, xuất CSV và phân vai trong cổng nội bộ. Sơ đồ hỗ trợ đánh số theo nhóm, đánh dấu lối đi, chặn ghế theo suất và chọn ghế liền nhau.
- Trình duyệt Chromium đã thử luồng đặt vé miễn phí, thanh toán thất bại rồi thử lại, đọc QR từ camera mô phỏng, kiểm quyền nhân viên soát vé, CSV, nhập sơ đồ và chọn ghế theo lối đi.
- [Gói bàn giao mã nguồn Végo (`v1.0.0`)](tuan-02/vego-aws-tuan-02-v3.zip) gồm mã nguồn, gói triển khai EC2, migration, kiểm thử tích hợp và hướng dẫn. Kiểm chứng ALB/ASG/RDS trên AWS cần chạy trong phiên Learner Lab.
