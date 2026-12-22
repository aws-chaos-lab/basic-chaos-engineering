# Hướng dẫn triển khai, chạy thử và Rollback — Tuần 3

Tài liệu vận hành cho phiên chạy thử Tuần 3 trên AWS Learner Lab (`us-east-1`, tag `Project=basic-chaos-engineering`, `Owner=24110226-24110195`).

## 1. Chuẩn bị đầu phiên (Preflight)

- [ ] Xác nhận đúng vùng `us-east-1`, Account ID và ngân sách Learner Lab.
- [ ] Dựng hạ tầng Multi-AZ (VPC 2 AZ, RDS PostgreSQL Multi-AZ private, S3, SSM Parameter Store `db-password` & `secret-key`, ALB + ASG `2/2/3`) dùng gói Végo `v1.1.1` (`tuan-02/web-week3.tar.gz`).
- [ ] Bật **ASG Group Metrics** (*Auto Scaling Group → Monitoring → Enable group metrics collection*) để CloudWatch ghi `GroupInServiceInstances` và `GroupDesiredCapacity`.
- [ ] Kiểm tra Security Group, quyền `LabRole` / `LabInstanceProfile` và chạy Lambda chỉ đọc `tuan-02/lambda_check_targets.py` (`ready: true`).

## 2. Dựng CloudWatch Dashboard (Huy)

Điền ARN suffix thực tế của ALB, Target Group, tên ASG và ID RDS vào template [dashboard/cloudwatch-dashboard.json](dashboard/cloudwatch-dashboard.json):

```powershell
python tuan-03/dashboard/render_dashboard.py `
  --alb "app/basic-chaos-alb/<ALB_ID>" `
  --tg "targetgroup/basic-chaos-tg/<TG_ID>" `
  --asg "basic-chaos-asg" `
  --rds "basic-chaos-pg"
```

Sau đó dán nội dung file vừa xuất vào **CloudWatch → Dashboards → Create dashboard → Actions → View/edit source** (hoặc chạy lệnh `aws cloudwatch put-dashboard` mà script in ra).

## 3. Đo đường cơ sở (Baseline 5 phút — Huy)

Chạy từ máy cá nhân (`1 req/s` song song `/health` và `/db` trong 300 giây):

```powershell
python tuan-03/scripts/probe_http.py `
  --base-url "http://<ALB_DNS_NAME>" `
  --duration 300 `
  --output "tuan-03/ket-qua/baseline-5m.csv"
```

Khi chạy từng kịch bản chaos, đặt `--duration 0` để đo liên tục trước/trong/sau sự cố (nhấn `Ctrl+C` khi kết thúc), sau đó phân tích lại thời gian phục hồi bằng:

```powershell
python tuan-03/scripts/probe_http.py `
  --analyze "tuan-03/ket-qua/sc01-run1.csv" `
  --fault-start-utc "2026-12-23T08:15:00Z"
```

## 4. Điều kiện an toàn & Dừng khẩn cấp

- Toàn bộ script Lambda (`01–03`) mặc định `dry_run: true` và kiểm tra: đúng vùng `us-east-1`, đúng tag `Project`/`Owner`, đủ ≥ 2 target khỏe ở ≥ 2 AZ trước khi tiêm lỗi.
- **Dừng ngay** bước tiêm lỗi tiếp theo nếu:
  - Toàn bộ target đều `Unhealthy` (0 target khỏe trên ALB), hoặc
  - Thời gian phục hồi vượt ngưỡng đã chốt trong [KE-HOACH.md](KE-HOACH.md).
- Với Kịch bản 04 (RDS Multi-AZ failover): khi failover đã kích hoạt, không tiêm thêm lỗi khác cho đến khi RDS quay về `Available`.

## 5. Payload chạy & Rollback cho 5 kịch bản

> Tạo hàm Lambda Python 3.12 gắn `LabRole`, đặt **Timeout = 15s**, dán trực tiếp từng file script vào Console. Chạy test với `"dry_run": true` trước, xác nhận đúng mục tiêu rồi mới đổi `"dry_run": false`.

| ID | File script | Payload tiêm lỗi (Test Event) | Rollback / Khôi phục |
| --- | --- | --- | --- |
| **01** (Huy) | [lambda_chaos_01_stop_ec2.py](scripts/lambda_chaos_01_stop_ec2.py) | `{"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": false}` | ASG tự thay máy mới. Nếu cần hủy sớm: `{"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-...", "dry_run": false}` |
| **02** (Huy) | [lambda_chaos_02_ssm_stop_app.py](scripts/lambda_chaos_02_ssm_stop_app.py) | `{"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": false}` | Chờ ALB đánh Unhealthy và ASG thay máy. Hủy sớm: `{"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-...", "dry_run": false}` |
| **03** (Huy) | [lambda_chaos_03_az_standby.py](scripts/lambda_chaos_03_az_standby.py) | `{"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": false}` *(giữ 2 phút)* | Chạy ngay object `rollback_payload` mà Lambda trả về (thoát `Standby` và khôi phục `MinSize=2, DesiredCapacity=2`) |
| **04** (Đạt) | *(Đạt bổ sung)* | Lambda `RDS RebootDBInstance` (`ForceFailover=True`) | Chờ RDS `Available`, kiểm tra vé cũ, tạo vé mới & idempotency |
| **05** (Đạt) | *(Đạt bổ sung)* | SSM bật `slow-db.json` có TTL trên 1 EC2 | Xóa/tắt `slow-db.json` qua SSM hoặc chờ hết TTL |

## 6. Kiểm thử local không cần AWS

```powershell
python -m unittest discover -s tuan-03/scripts -p "test_*.py" -v
```

## 7. Dọn tài nguyên cuối phiên

- [ ] Lưu đầy đủ JSON dashboard, CSV baseline/kịch bản và ảnh minh chứng (Account ID, Region, thời gian) vào `tuan-03/`.
- [ ] Xóa tài nguyên theo thứ tự: `ASG` → `ALB / Target Group` → `CloudWatch Dashboard` → `Lambda` → `RDS / Snapshot` → `Launch Template / S3 / SSM` → `CloudFormation stack`.
- [ ] Chụp ảnh xác nhận stack `DELETE_COMPLETE` và ngân sách Learner Lab, cập nhật [WORKLOG.md](../WORKLOG.md).
