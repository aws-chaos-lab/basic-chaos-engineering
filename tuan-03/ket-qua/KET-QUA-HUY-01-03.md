# Kết quả chạy thử Tuần 3 — Phạm Quốc Huy (`24110226`)

- **Ngày thực hiện:** `24/12/2026` · **Vùng:** `us-east-1` · **Account ID:** `790881789221`
- **Hạ tầng triển khai:** 1-Click CloudFormation [full-stack.yaml](../ha-tang/full-stack.yaml) (stack `basic-chaos-week3`), gói Végo `v1.1.1` (`s3://basic-chaos-vego/event-tickets/v1.1.1/web-week3.tar.gz`), ALB `basic-chaos-alb`, TG `basic-chaos-tg`, ASG `basic-chaos-asg` (`2/2/3`, ELB health check, Group Metrics `1Minute`), RDS PostgreSQL Multi-AZ private `basic-chaos-pg`.
- **Kiểm tra đầu phiên:** `init-db` thành công (`Database schema and demo events are ready.`), Lambda `basic-chaos-check-targets` trả `"ready": true` (2 EC2 `Online`/`Healthy` ở `us-east-1a` và `us-east-1b`, RDS `multi_az: true`, `publicly_accessible: false`), CloudWatch Dashboard `basic-chaos-week3` hiển thị đủ 6 widget.

## Bảng tổng hợp số liệu thực đo (Baseline + Kịch bản 01–03)

| Bài đo | Thời điểm tiêm lỗi (UTC) | `/db` Thành công | `/db` Phục hồi (10x 2xx) | `/db` p50 / p95 | Phục hồi đủ 2 target `Healthy` (2 AZ) | Dữ liệu & Minh chứng |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| **Baseline (5 phút)** | `07:57–08:02Z` | **100.00%** (`294/294`) | `0.0s` | `538.6 / 607.1 ms` | `2/2` (cân tải `149 / 145`) | [baseline-5m.csv](baseline-5m.csv), [01-dashboard-baseline.jpg](../minh-chung/01-dashboard-baseline.jpg) |
| **01 · Stop EC2 (`us-east-1b`)** | `08:09:12Z` (`i-0bbfa5dd3ea668727`) | **96.39%** *(5p sau lỗi: `267/277`, `5` 5xx + `5` timeout)* | `39.8s` | `538.5 / 616.4 ms` | **`166.8s` (~2.78 phút)** (`i-0eaa9978ecccc717d`) — **ĐẠT (< 5p)** | [sc01-stop-ec2.csv](sc01-stop-ec2.csv), [sc01-lambda-output.json](sc01-lambda-output.json), `02a`–`02d` |
| **02 · SSM Stop App (`us-east-1b`)** | `08:22:44Z` (`i-0eaa9978ecccc717d`) | **96.50%** *(5p sau lỗi: `276/286`, `10` 5xx, `0` timeout)* | `23.3s` | `538.7 / 603.9 ms` | **`192.3s` (~3.20 phút)** (`i-0962cd74a0c6a5124`) — **ĐẠT (< 5p)** | [sc02-ssm-stop-app.csv](sc02-ssm-stop-app.csv), [sc02-lambda-output.txt](sc02-lambda-output.txt), `03a`–`03c` |
| **03 · AZ Standby 2p + Rollback (`us-east-1b`)** | `08:35:20Z` *(Rollback `08:38:06Z`)* | **100.00%** (`439/439`, `0` lỗi) | **`0.0s`** | `538.5 / 566.7 ms` | **`2/2` `InService`/`Healthy`** sau Rollback — **ĐẠT (≥ 99%)** | [sc03-az-standby.csv](sc03-az-standby.csv), [sc03-lambda-inject.txt](sc03-lambda-inject.txt), [sc03-lambda-rollback.txt](sc03-lambda-rollback.txt), `04a`–`04d` |

## Nhận xét & Điểm cần tinh chỉnh trước Tuần 4

1. **Khác biệt giữa lỗi đột ngột (01, 02) và rút tải có kiểm soát (03):**
   - Kịch bản `03` (`EnterStandby` + graceful deregistration `30s`) đạt **100.00% thành công** trên `/db` (`439/439`, `0` lỗi).
   - Kịch bản `01` (`StopInstances`) chịu `5` lỗi 5xx + `5` network timeout trong `39.8s` đầu vì EC2 chết đột ngột giữa kết nối TCP; Kịch bản `02` (`systemctl stop`) có `0` timeout (`10` lỗi 502 trong `23.3s`) vì OS còn sống và trả `TCP RST` ngay lập tức.
2. **Đề xuất tối ưu cho Tuần 4 để đẩy tỷ lệ thành công `/db` của 01–02 lên ≥ 99%:**
   - Hạ `HealthCheckIntervalSeconds` của Target Group từ `15s` xuống `5s` (giữ `UnhealthyThresholdCount: 2`, `HealthCheckTimeoutSeconds: 4`), giúp cắt giảm cửa sổ phát hiện target chết từ ~`23–40s` xuống ~`10–14s`.
   - Có thể đóng gói 4 file Lambda lên S3 và gộp luôn vào `full-stack.yaml` để triển khai Tuần 4 hoàn toàn 1-click.
3. **Dọn dẹp cuối phiên:** Đã xóa Dashboard, 4 hàm Lambda, khóa SSM `/basic-chaos/locks/basic-chaos-asg` và xóa 1-click stack `basic-chaos-week3` (`DELETE_COMPLETE`, ngân sách Learner Lab giữ nguyên `Used $0.1 of $50`, xem `05a`–`05b`).
