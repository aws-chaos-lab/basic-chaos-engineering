# Basic Chaos Engineering trên AWS Learner Lab

Cloud Computing đợt 2, HK1 2026–2027 · Nhóm Advanced  
GVHD Huỳnh Xuân Phụng · Trạng thái đang thực hiện  
Thành viên: Phạm Quốc Huy (`24110226`) · Phan Tiến Đạt (`24110195`)

[Đề bài và định hướng (La bàn dự án)](DE-BAI-VA-DINH-HUONG.md)

## Mục tiêu

Triển khai **web đăng ký vé sự kiện** qua Application Load Balancer (ALB), EC2 Auto Scaling Group (ASG) trên hai Availability Zone (AZ) và RDS Multi-AZ. Khách chọn sự kiện, đăng ký vé và nhận mã đăng ký. Dùng Lambda và Systems Manager (SSM) với script tự viết để chạy ít nhất năm thí nghiệm. Quan sát hệ thống bằng CloudWatch và ghi giả thuyết, kết quả, bài học cho từng lần chạy.

## Lịch bốn tuần

| Tuần | Kết quả cần có | Giờ mỗi SV |
| --- | --- | --- |
| [1](tuan-01/) | Kiến trúc, nền tảng mạng, kiểm tra quyền và tagging | 8 giờ |
| [2](tuan-02/) | Ứng dụng chạy qua ALB, ASG hai AZ, RDS Multi-AZ và SSM | 8 giờ |
| [3](tuan-03/) | Dashboard, đường cơ sở và năm kịch bản đã chạy thử | 8 giờ |
| [4](tuan-04/) | Kết quả thực đo, báo cáo, video, chi phí và minh chứng dọn tài nguyên | 8 giờ |

Nhật ký công việc theo tuần được cập nhật tại [WORKLOG.md](WORKLOG.md).

## Ràng buộc Learner Lab

- Chọn `us-east-1` cho toàn bộ đề tài. Các vùng được đề bài cho phép là `us-east-1` và `us-west-2`.
- Dùng `LabRole` và `LabInstanceProfile` theo quyền có sẵn. Không tạo IAM user/role. Không dùng AWS FIS.
- EC2 chỉ dùng cỡ nano đến large. Tối đa 9 instance và 32 vCPU chạy đồng thời mỗi vùng. Tổng EBS tối đa 100 GB với gp2/gp3. Cấu hình dự kiến gồm 2 EC2 micro, mỗi máy 8 GB gp3, ASG tối đa 3 EC2 và dùng máy cá nhân làm máy đo.
- Gắn `Project=basic-chaos-engineering` và `Owner=24110226-24110195` cho tài nguyên hỗ trợ tag, bao gồm tag lan truyền từ ASG tới EC2 và tag cho volume trong Launch Template.
- Dừng hoặc xóa tài nguyên sau mỗi phiên. Nếu cần xóa, lưu cấu hình, log và kết quả trước. Kiểm tra tài nguyên còn tính phí và báo cáo chi phí cuối đợt.
- Chạy trên AWS Learner Lab với dữ liệu thử. Lưu ảnh Console/CLI thể hiện Account ID, Region và thời gian. Tránh đưa credentials, session token và mật khẩu lên Git hoặc vào video.
