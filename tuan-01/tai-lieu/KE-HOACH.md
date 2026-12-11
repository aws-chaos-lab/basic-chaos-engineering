# Kế hoạch và thiết kế kiến trúc tuần 1

[Trang chủ tuần 1](../README.md) · [Hồ sơ triển khai & minh chứng](TRIEN-KHAI.md) · [Sơ đồ kiến trúc (PNG)](../kien-truc/KIEN-TRUC.png) · [File gốc draw.io](../kien-truc/KIEN-TRUC.drawio) · [Template CloudFormation](../ha-tang/network.yaml)

## Phân công công việc tuần 1

| Thành viên | Phụ trách | Giờ thực tế |
| --- | --- | ---: |
| Phạm Quốc Huy (`24110226`) | Nghiên cứu mạng VPC, ALB, ASG trên 2 AZ; rà soát và sửa rule outbound của `AppSecurityGroup` trong `network.yaml`; triển khai stack trên Learner Lab, kiểm chứng cách ly mạng/tag, chụp minh chứng và xóa stack cuối phiên. | 8.5 |
| Phan Tiến Đạt (`24110195`) | Nghiên cứu RDS PostgreSQL Multi-AZ, SSM Run Command, Lambda và CloudWatch; vẽ sơ đồ kiến trúc trên draw.io; kiểm tra quyền `LabRole` và `LabInstanceProfile` trên Learner Lab; phác thảo 5 kịch bản tiêm lỗi cho tuần 3 và cập nhật worklog. | 8.5 |

## Kiến trúc tổng thể trên `us-east-1`

![Sơ đồ kiến trúc Basic Chaos Engineering](../kien-truc/KIEN-TRUC.png)

Hệ thống phục vụ ứng dụng web đăng ký vé sự kiện chạy trên một VPC duy nhất (`10.42.0.0/16`) trải qua hai Availability Zone `us-east-1a` và `us-east-1b`:

1. Tầng cân bằng tải và ứng dụng (`PublicA` `10.42.1.0/24` và `PublicB` `10.42.2.0/24`):
   - Application Load Balancer đặt trên hai public subnet, chỉ mở cổng `TCP 80` cho địa chỉ IPv4 `/32` của máy đo (`TesterCidr`).
   - Các EC2 trong Auto Scaling Group (`min=2`, `desired=2`, `max=3`) đặt trực tiếp ở hai public subnet và nhận IPv4 public để gọi HTTPS (`TCP 443`) ra AWS Systems Manager, S3 và kho gói cài đặt qua Internet Gateway mà không tốn phí NAT Gateway (`$0.045/giờ`).
   - Dù EC2 có IPv4 public, `AppSecurityGroup` đóng hoàn toàn cổng SSH (`TCP 22`) và chỉ nhận kết nối `TCP 8080` đi qua `AlbSecurityGroup`. Mọi thao tác quản trị và tiêm lỗi bên trong máy ảo đều đi qua SSM Agent.
2. Tầng cơ sở dữ liệu (`DbA` `10.42.11.0/24` và `DbB` `10.42.12.0/24`):
   - Amazon RDS PostgreSQL bật chế độ `Multi-AZ DB instance` (1 Primary và 1 Standby đồng bộ sang AZ còn lại) nằm trong `DbSubnetGroup` gồm hai private subnet.
   - Bảng định tuyến `PrivateRoutes` chỉ chứa route nội bộ `10.42.0.0/16 -> local`, không có route ra Internet Gateway hay NAT Gateway. `DbSecurityGroup` chỉ nhận kết nối `TCP 5432` từ `AppSecurityGroup`.
3. Tầng điều phối thí nghiệm và giám sát:
   - Do đề bài và Learner Lab không cho phép dùng AWS FIS, nhóm tự viết script tiêm lỗi thực thi qua AWS Lambda (gắn `LabRole`) kết hợp SSM Run Command tới các EC2 (gắn `LabInstanceProfile`).
   - Toàn bộ chỉ số sức khỏe của ALB Target Group, EC2/ASG, RDS và nhật ký thời điểm tiêm lỗi được gom về một CloudWatch Dashboard để theo dõi liên tục trong lúc chạy thí nghiệm.

## Định hướng 5 kịch bản thí nghiệm chịu lỗi (chuẩn bị cho tuần 3)

Nền tảng mạng tuần 1 được thiết kế để hỗ trợ đủ 5 kịch bản tiêm lỗi có kiểm soát:

| Mã | Kịch bản tiêm lỗi | Công cụ thực thi | Kỳ vọng hệ thống tự phục hồi |
| --- | --- | --- | --- |
| TN-01 | Dừng đột ngột 1 máy chủ EC2 đang xử lý request | Lambda gọi `ec2:StopInstances` | ALB phát hiện target unhealthy, dồn lưu lượng sang EC2 ở AZ còn lại; ASG tự khởi tạo instance mới bù vào. |
| TN-02 | Làm sập tiến trình web Python trên 1 EC2 (máy ảo vẫn bật) | Lambda gọi SSM `AWS-RunShellScript` dừng `systemd` service | Health check `/health` trên cổng `8080` báo lỗi, ALB ngắt lưu lượng khỏi máy lỗi trong khi instance khỏe vẫn ghi vé bình thường. |
| TN-03 | Mô phỏng mất khả năng phục vụ ứng dụng tại toàn bộ 1 AZ | Script Lambda/SSM cô lập hoặc dừng toàn bộ instance thuộc `us-east-1a` | Lưu lượng người dùng chuyển hoàn toàn sang nhánh `us-east-1b`; ASG cân bằng lại số lượng instance theo cấu hình. |
| TN-04 | Ép chuyển đổi dự phòng cơ sở dữ liệu (RDS Multi-AZ Failover) | Lambda hoặc CLI gọi `rds:RebootDBInstance` với `ForceFailover=true` | RDS tự chuyển vai trò Primary sang bản Standby ở AZ đối diện, DNS endpoint giữ nguyên, web chỉ gián đoạn ngắn rồi tự kết nối lại. |
| TN-05 | Gây nghẽn/chậm truy vấn PostgreSQL | SSM Run Command chạy truy vấn giữ khóa hoặc `pg_sleep` tạo tải DB | Quan sát độ trễ phản hồi tăng trên CloudWatch Dashboard và kiểm tra cơ chế timeout/xử lý lỗi của ứng dụng web mà không làm treo toàn bộ worker. |

## Tiêu chí hoàn thành tuần 1

- Có sơ đồ kiến trúc nguồn `.drawio` và ảnh `.png` thể hiện đúng vùng `us-east-1`, 2 AZ, 4 subnet, chuỗi 3 security group, Lambda/SSM và CloudWatch.
- Triển khai thành công template [network.yaml](../ha-tang/network.yaml) trên tài khoản AWS Learner Lab thật, kiểm tra đủ quyền `LabRole` và `LabInstanceProfile` cho tuần 2–3.
- Chụp đủ minh chứng có Account ID, Region, thời gian; xóa sạch stack cuối phiên (`DELETE_COMPLETE`, chi phí `$0 / $50`) và ghi nhận vào [WORKLOG.md](../../WORKLOG.md).
