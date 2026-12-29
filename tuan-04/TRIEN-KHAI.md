# Hướng dẫn triển khai chạy chính thức, kiểm kê chi phí và dọn lab — Tuần 4

Tài liệu vận hành cho phiên chạy chính thức Tuần 4 trên AWS Learner Lab (`us-east-1`, tag `Project=basic-chaos-engineering`, `Owner=24110226-24110195`).

## 1. Thay đổi kỹ thuật so với Tuần 3

- **Tối ưu ALB Target Group Health Check & Xác minh SHA-256 gói S3** trong [ha-tang/full-stack.yaml](ha-tang/full-stack.yaml):
  - `HealthCheckIntervalSeconds`: `15` → **`5`**
  - `HealthCheckTimeoutSeconds`: `5` → **`4`** *(bắt buộc nhỏ hơn interval theo ràng buộc AWS ALB)*
  - `UnhealthyThresholdCount`: giữ **`2`**
  - Mục tiêu: rút ngắn cửa sổ phát hiện target chết ở Kịch bản `01–02` từ `23–40s` xuống `~10–14s` để đẩy tỷ lệ thành công `/db` tiến sát/vượt mốc `≥ 99%`.
  - Bổ sung tham số `AppArtifactSha256` kiểm tra `sha256sum -c` gói `web.tar.gz` tải từ S3 trước khi giải nén/cài `pip` dưới quyền root.
- **Tái sử dụng công cụ đã kiểm duyệt ở Tuần 3** (không nhân bản mã nguồn):
  - CloudWatch Dashboard: [../tuan-03/dashboard/render_dashboard.py](../tuan-03/dashboard/render_dashboard.py)
  - Công cụ đo HTTP CSV: [../tuan-03/scripts/probe_http.py](../tuan-03/scripts/probe_http.py)
  - 5 hàm Lambda tiêm lỗi + rollback: [../tuan-03/scripts/](../tuan-03/scripts/)

## 2. Preflight trước khi chạy chính thức

- [ ] Ghi lại **Git commit hiện tại** (`git rev-parse --short HEAD`), **Account ID**, **Region (`us-east-1`)**, quota EC2/EBS và ngân sách đầu phiên.
- [ ] Chuẩn bị 2 tham số SSM `SecureString` (`/basic-chaos/event-tickets/db-password`, `/basic-chaos/event-tickets/secret-key`) và gói S3 `web-week3.tar.gz` (`v1.1.1`) như mục 1 của [../tuan-03/TRIEN-KHAI.md](../tuan-03/TRIEN-KHAI.md).
- [ ] Tạo stack `basic-chaos-week4` bằng [ha-tang/full-stack.yaml](ha-tang/full-stack.yaml) (`TesterCidr` là IPv4 `/32` hiện tại, giữ đúng `AppArtifactSha256` khớp `tuan-02/web-week3.tar.gz`, gắn stack tags `Project=basic-chaos-engineering` và `Owner=24110226-24110195`).
- [ ] **Lưu ý an toàn HTTP demo:** Vì AWS Learner Lab không có tên miền/ACM để bật HTTPS trên ALB, luồng đăng nhập và cookie phiên đi qua HTTP (đã giới hạn nguồn bằng `TesterCidr /32`). **Chỉ dùng tài khoản giả lập và dữ liệu thử**, không nhập mật khẩu thật; nếu triển khai có chứng chỉ HTTPS thì bật `TICKETS_COOKIE_SECURE=1`.
- [ ] Chờ 2 EC2 ở 2 AZ đều `Online` trong SSM và `Healthy` trên Target Group → chạy `init-db` qua SSM → xác nhận `/health` và `/db` trả `200` → chạy `lambda_check_targets.py` trả `ready: true`.
- [ ] **Cấu hình 5 hàm Lambda Chaos (`01–05`) theo phiên lab hiện tại:** dùng `Python 3.12`, gắn role có sẵn `LabRole`, `Timeout = 15s`, đặt biến môi trường `EXPECTED_ACCOUNT_ID=<ACCOUNT_ID_PHIEN_HIEN_TAI>` (riêng Kịch bản `04` bắt buộc ghim thêm `ASG_NAME` và `DB_IDENTIFIER` từ tab Outputs của stack `basic-chaos-week4`). Luôn chạy `"dry_run": true` trước mỗi kịch bản để xác nhận đúng mục tiêu.
- [ ] Dựng CloudWatch Dashboard `basic-chaos-week4` từ Outputs của stack (chú ý đặt đúng `--dashboard-name basic-chaos-week4`, không dùng tên mặc định `basic-chaos-week3` mà script in ra):

```powershell
python tuan-03/dashboard/render_dashboard.py `
  --alb "app/basic-chaos-alb/<ALB_ID>" `
  --tg "targetgroup/basic-chaos-tg/<TG_ID>" `
  --asg "basic-chaos-asg" `
  --rds "basic-chaos-pg" `
  --output "tuan-04/ket-qua/cloudwatch-dashboard-week4.json"

aws cloudwatch put-dashboard `
  --region us-east-1 `
  --dashboard-name basic-chaos-week4 `
  --dashboard-body file://tuan-04/ket-qua/cloudwatch-dashboard-week4.json
```

## 3. Quy trình chạy chính thức 5 kịch bản (`01–05`)

- Chạy **Baseline 5 phút** trước khi tiêm lỗi và lưu vào `tuan-04/ket-qua/`:

```powershell
python tuan-03/scripts/probe_http.py `
  --base-url "http://<ALB_DNS_NAME>" `
  --duration 300 `
  --output "tuan-04/ket-qua/baseline-5m.csv"
```

- Chạy tuần tự từng kịch bản (giữ nguyên quy tắc khóa SSM `/basic-chaos/locks/basic-chaos-asg` và chờ ổn định `2/2 Healthy` + đợi `≥ 30s` sau khi xóa khóa giữa 2 kịch bản như [../tuan-03/TRIEN-KHAI.md](../tuan-03/TRIEN-KHAI.md)):
  - **Phạm Quốc Huy (`24110226`):** `01` (Stop EC2), `02` (SSM Stop App), `03` (AZ Standby 2 phút + Rollback).
  - **Phan Tiến Đạt (`24110195`):** `04` (RDS Multi-AZ ForceFailover + xác minh vé cũ/mới/idempotency + RDS Events), `05` (SSM slow-db TTL + xác minh `/health` không lỗi `5xx` + p95 phục hồi).
- Lưu CSV vào `tuan-04/ket-qua/` và ảnh CloudWatch/Console vào `tuan-04/minh-chung/` theo chuẩn đặt tên:
  - `EXP-01_YYYYMMDD-HHMMSSZ_dashboard.png`
  - `EXP-02_YYYYMMDD-HHMMSSZ_dashboard.png`
  - `EXP-03_YYYYMMDD-HHMMSSZ_dashboard.png`
  - `EXP-04_YYYYMMDD-HHMMSSZ_dashboard.png`
  - `EXP-05_YYYYMMDD-HHMMSSZ_dashboard.png`
- Phân tích lại từng file CSV và điền kết quả vào [MAU-KET-QUA.md](MAU-KET-QUA.md):

```powershell
python tuan-03/scripts/probe_http.py `
  --analyze "tuan-04/ket-qua/exp01-stop-ec2.csv" `
  --fault-start-utc "<YYYY-MM-DDTHH:MM:SSZ>"
```

## 4. Xuất dữ liệu, Kiểm kê chi phí & Dọn sạch cuối đợt

1. **Trước khi xóa:** xuất/lưu đủ CSV, log Lambda/SSM/RDS Events, ảnh CloudWatch Dashboard, ảnh ngân sách Learner Lab (ghi rõ thời điểm và đơn vị USD).
2. **Xóa tài nguyên ngoài stack:** CloudWatch Dashboard `basic-chaos-week4`, các hàm Lambda chaos (`01–05` và `check-targets`), khóa SSM `/basic-chaos/locks/*` và 2 tham số `/basic-chaos/event-tickets/*` (nếu kết thúc hẳn môn học), object/bucket S3 nếu không còn dùng.
3. **Xóa hạ tầng đúng thứ tự:**
   - Với CloudFormation: xóa stack `basic-chaos-week4` (tự gỡ ASG trước để không tạo lại EC2 → ALB/Target Group → RDS không tạo final snapshot → VPC).
   - Nếu xóa thủ công: `ASG` → `ALB / Target Group` → `RDS (bỏ tick Create final snapshot)` → `EC2 / EBS` → `Launch Template` → `VPC / EIP / SG`.
4. **Kiểm kê sau dọn:** chụp ảnh xác nhận trống tài nguyên tính phí (EC2 Instances/Volumes/EIPs, RDS Instances/Snapshots, Load Balancers, CloudFormation `DELETE_COMPLETE`) có **Account ID, Region và thời gian**, lưu vào `tuan-04/minh-chung/` và cập nhật [MAU-KET-QUA.md](MAU-KET-QUA.md) cùng [../WORKLOG.md](../WORKLOG.md).
