# Hướng dẫn triển khai, chạy thử và Rollback — Tuần 3

Tài liệu vận hành cho phiên chạy thử Tuần 3 trên AWS Learner Lab (`us-east-1`, tag `Project=basic-chaos-engineering`, `Owner=24110226-24110195`).

## 1. Chuẩn bị đầu phiên (Preflight)

- [ ] Xác nhận đúng vùng `us-east-1`, Account ID và ngân sách Learner Lab.
- [ ] Dựng hạ tầng Multi-AZ (VPC 2 AZ, RDS PostgreSQL Multi-AZ private, S3, SSM Parameter Store `db-password` & `secret-key`, ALB + ASG `2/2/3`) dùng gói Végo `v1.1.1` (`tuan-02/web-week3.tar.gz`).
- [ ] Bật **ASG Group Metrics** (*Auto Scaling Group → Monitoring → Enable group metrics collection*) để CloudWatch ghi `GroupInServiceInstances` và `GroupDesiredCapacity`.
- [ ] Kiểm tra Security Group, quyền `LabRole` / `LabInstanceProfile` (bao gồm `ssm:PutParameter` và `ssm:GetParameter` trên `/basic-chaos/locks/*` cho khóa chống chạy chồng chéo) và chạy Lambda chỉ đọc `tuan-02/lambda_check_targets.py` (`ready: true`).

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

- Toàn bộ script Lambda (`01–05`) yêu cầu biến môi trường `EXPECTED_ACCOUNT_ID` (ví dụ `790881789221`), mặc định `dry_run: true` (chỉ nhận kiểu boolean JSON `true`/`false`), khóa cố định vùng `us-east-1` và tag `Project`/`Owner` trên cả ASG lẫn EC2/RDS, đồng thời xác minh trực tiếp **ALB Target Group** còn ít nhất 1 target `healthy` bên ngoài tập mục tiêu (và đủ 2 target `healthy` trước khi kích hoạt RDS failover) và không có máy nào đang `Standby`/`Pending`/`Terminating`.
- **Dừng ngay** bước tiêm lỗi tiếp theo nếu:
  - Toàn bộ target đều `Unhealthy` (0 target khỏe trên ALB), hoặc
  - Thời gian phục hồi vượt ngưỡng đã chốt trong [KE-HOACH.md](KE-HOACH.md).
- Với Kịch bản 04 (RDS Multi-AZ failover): khi failover đã kích hoạt, không tiêm thêm lỗi khác cho đến khi RDS quay về `Available`.

## 5. Payload chạy & Rollback cho 5 kịch bản

> Tạo hàm Lambda Python 3.12 gắn `LabRole`, đặt **Timeout = 15s**, thêm biến môi trường `EXPECTED_ACCOUNT_ID=790881789221` (và tùy chọn `ASG_NAME=basic-chaos-asg`), dán trực tiếp từng file script vào Console. Chạy test với `"dry_run": true` trước, xác nhận đúng mục tiêu rồi mới đổi `"dry_run": false`.
> **Mở khóa giữa hai kịch bản:** Mỗi lần inject sẽ tạo khóa SSM `/basic-chaos/locks/basic-chaos-asg` (`Overwrite=False`) và Lambda **không bao giờ tự xóa khóa** (kể cả khi rollback hoặc lỗi mạng lúc inject, tránh mất khóa khi AWS đã nhận lệnh). Trước khi xóa khóa để chạy kịch bản kế tiếp, xác nhận đủ 3 bước:
> 1. Mọi lệnh SSM Run Command liên quan (tra bằng `ssm_command_id` hoặc lịch sử theo instance/thời điểm/`Comment`: `aws ssm list-commands --region us-east-1 --instance-id <INSTANCE_ID>`, kể cả khi `SendCommand` bị mất phản hồi) đều đã về trạng thái cuối (`Success`/`Failed`/`TimedOut`/`Cancelled`),
> 2. ALB có đủ 2 target `Healthy` và ASG có đủ 2 máy `InService` ở 2 AZ,
> 3. Xóa khóa và **chờ ít nhất 30 giây** (yêu cầu của AWS SSM `DeleteParameter`) trước khi tạo khóa lượt kế tiếp:
>    `aws ssm delete-parameter --region us-east-1 --name /basic-chaos/locks/basic-chaos-asg`

| ID | File script | Payload tiêm lỗi (Test Event) | Rollback / Khôi phục |
| --- | --- | --- | --- |
| **01** (Huy) | [lambda_chaos_01_stop_ec2.py](scripts/lambda_chaos_01_stop_ec2.py) | `{"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": false}` | ASG tự thay máy mới. Nếu cần hủy sớm: `{"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-...", "dry_run": false}` |
| **02** (Huy) | [lambda_chaos_02_ssm_stop_app.py](scripts/lambda_chaos_02_ssm_stop_app.py) | `{"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": false}` | Chờ ALB đánh Unhealthy và ASG thay máy. Hủy sớm: `{"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-...", "dry_run": false}` |
| **03** (Huy) | [lambda_chaos_03_az_standby.py](scripts/lambda_chaos_03_az_standby.py) | `{"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": false}` *(giữ 2 phút)* | Xác nhận instance đã vào `Standby`, sau đó chạy `rollback_payload` mà Lambda trả về (thoát `Standby`, nâng lại `MinSize` nếu cần mà không ghi đè scale-out; nếu trạng thái là `exiting_standby_pending` thì chạy kiểm tra lại đến khi `rolled_back`) |
| **04** (Đạt) | [lambda_chaos_04_rds_failover.py](scripts/lambda_chaos_04_rds_failover.py) | `{"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg", "dry_run": false}` | Không hủy ngang khi failover đang chạy. Theo dõi bằng `{"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg", "action": "status", "duration_minutes": 30}` đến khi RDS `available`, sau đó kiểm tra vé cũ, tạo vé mới & idempotency |
| **05** (Đạt) | [lambda_chaos_05_ssm_slow_db.py](scripts/lambda_chaos_05_ssm_slow_db.py) | `{"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "sleep_seconds": 2, "ttl_seconds": 120, "dry_run": false}` | Đợi hết TTL hoặc chạy ngay `rollback_payload` (`{"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-...", "dry_run": false}`) để xóa `/etc/event-tickets/slow-db.json` và xác nhận `/db` p95 hồi phục |

## 6. Kiểm thử local không cần AWS

```powershell
python -m unittest discover -s tuan-03/scripts -p "test_*.py" -v
```

## 7. Dọn tài nguyên cuối phiên

- [ ] Lưu đầy đủ JSON dashboard, CSV baseline/kịch bản và ảnh minh chứng (Account ID, Region, thời gian) vào `tuan-03/`.
- [ ] Xóa tài nguyên theo thứ tự: `ASG` → `ALB / Target Group` → `CloudWatch Dashboard` → `Lambda` → `RDS / Snapshot` → `Launch Template / S3 / SSM` → `CloudFormation stack`.
- [ ] Chụp ảnh xác nhận stack `DELETE_COMPLETE` và ngân sách Learner Lab, cập nhật [WORKLOG.md](../WORKLOG.md).
