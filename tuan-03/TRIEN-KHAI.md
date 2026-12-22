# Hướng dẫn triển khai, chạy thử và Rollback — Tuần 3

Tài liệu khung cho phiên chạy thử Tuần 3 trên AWS Learner Lab (`us-east-1`, tag `Project=basic-chaos-engineering`, `Owner=24110226-24110195`).

## 1. Chuẩn bị đầu phiên (Preflight)

- [ ] Xác nhận đúng vùng `us-east-1`, Account ID và ngân sách Learner Lab.
- [ ] Dựng hạ tầng Multi-AZ (VPC 2 AZ, RDS PostgreSQL Multi-AZ private, S3, SSM Parameter Store `db-password` & `secret-key`, ALB + ASG `2/2/3`) dùng gói Végo `v1.1.1` (`tuan-02/web-week3.tar.gz`).
- [ ] Kiểm tra Security Group, quyền `LabRole` / `LabInstanceProfile` và chạy kiểm tra mục tiêu chỉ đọc (`ready: true`).
- [ ] Mở sẵn CloudWatch Dashboard (`dashboard/`) trước khi đo baseline và chạy kịch bản.

## 2. Đo đường cơ sở (Baseline 5 phút)

- Chạy script đo HTTP (`scripts/`) gọi song song `/health` và `/db` với tần suất cố định (`1 req/s` mỗi endpoint) trong ít nhất **5 phút**.
- Lưu file CSV kết quả vào `ket-qua/` (gồm timestamp UTC, endpoint, HTTP status/timeout, latency ms, `X-App-Instance`).
- Chốt ngưỡng tỷ lệ thành công 2xx và độ trễ p95 trước khi bắt đầu tiêm lỗi.

## 3. Điều kiện an toàn & Dừng khẩn cấp

- Chạy từng kịch bản thủ công, mỗi lần chỉ tiêm **một** lỗi và ghi nhận `run_id`, thời điểm UTC, mục tiêu, kết quả.
- **Dừng ngay** bước tiêm lỗi tiếp theo nếu:
  - Toàn bộ target đều `Unhealthy` (0 target khỏe trên ALB), hoặc
  - Thời gian phục hồi vượt ngưỡng đã chốt trong [KE-HOACH.md](KE-HOACH.md).
- Với Kịch bản 04 (RDS Multi-AZ failover): khi failover đã kích hoạt, giữ nguyên không tiêm thêm lỗi khác cho đến khi RDS quay về `Available`.

## 4. Tóm tắt 5 kịch bản & Quy trình Rollback

| ID | Người phụ trách | Cơ chế tiêm lỗi | Rollback / Khôi phục | Minh chứng cần lưu |
| --- | --- | --- | --- | --- |
| 01 | Phạm Quốc Huy (`24110226`) | Lambda `EC2 StopInstances` 1 EC2 thuộc ASG | ASG tự thay máy mới (chờ đủ 2 target `Healthy` ở 2 AZ) | ASG Activity, Target health, CSV, Dashboard |
| 02 | Phạm Quốc Huy (`24110226`) | SSM dừng dịch vụ `event-tickets` trên 1 EC2 | Khởi động lại dịch vụ nếu hủy sớm, hoặc chờ ASG thay máy qua ELB health check | SSM Command ID, Target health, ASG Activity, CSV |
| 03 | Phạm Quốc Huy (`24110226`) | ASG đưa EC2 ở 1 AZ vào `Standby` (2 phút) | Thoát `Standby`, khôi phục `min/desired` gốc (`2/2`), chờ cân bằng 2 AZ | Trạng thái target theo AZ, ASG Activity, CSV |
| 04 | Phan Tiến Đạt (`24110195`) | Lambda `RDS RebootDBInstance` (`ForceFailover=True`) | Chờ RDS về `Available`, kiểm tra vé cũ, tạo vé mới & idempotency | RDS Events, `/health` & `/db` CSV, Dashboard |
| 05 | Phan Tiến Đạt (`24110195`) | SSM bật chế độ truy vấn chậm có TTL (`slow-db.json`) trên 1 EC2 | Xóa/tắt `slow-db.json` qua SSM hoặc chờ hết TTL, xác nhận p95 phục hồi | SSM Command ID, log ứng dụng, latency theo instance, CSV |

## 5. Dọn tài nguyên cuối phiên

- [ ] Lưu đầy đủ JSON dashboard, script, CSV và ảnh minh chứng vào `tuan-03/`.
- [ ] Xóa tài nguyên theo thứ tự: `ASG` → `ALB / Target Group` → `CloudWatch Dashboard` → `Lambda` → `RDS / Snapshot` → `Launch Template / S3 / SSM` → `CloudFormation stack`.
- [ ] Chụp ảnh xác nhận stack `DELETE_COMPLETE` và ngân sách Learner Lab, cập nhật [WORKLOG.md](../WORKLOG.md).
