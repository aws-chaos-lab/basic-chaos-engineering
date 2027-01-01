# Kết quả chạy chính thức Tuần 4 — Phạm Quốc Huy (`24110226`)

- **Ngày thực hiện:** `01/01/2027` · **Vùng:** `us-east-1` · **Account ID:** `790881789221` · **Git commit trước khi chạy:** `04dce23`
- **Hạ tầng triển khai:** 1-Click CloudFormation [tuan-04/ha-tang/full-stack.yaml](../ha-tang/full-stack.yaml) (stack `basic-chaos-week4`, `AppArtifactS3Uri = s3://basic-chaos-vego/event-tickets/v1.1.1/web.tar.gz` đã xác minh `AppArtifactSha256`), ALB Target Group health check **`5s / 4s / 2`**, ASG `basic-chaos-asg` (`2/2/3`, Group Metrics `1Minute`), RDS PostgreSQL Multi-AZ private `basic-chaos-pg`.
- **Kiểm tra đầu phiên:** `init-db` thành công qua SSM Run Command, `GET /health` & `GET /db` trả `200 OK` xoay vòng cả 2 AZ (`ip-10-42-1-48.ec2.internal` ở `us-east-1a` & `ip-10-42-2-205.ec2.internal` ở `us-east-1b`), CloudWatch Dashboard `basic-chaos-week4` lưu tại [cloudwatch-dashboard-week4-huy.json](cloudwatch-dashboard-week4-huy.json).

## Bảng tổng hợp số liệu thực đo chính thức (Baseline + EXP-01, EXP-02, EXP-03)

| Bài đo | Thời điểm tiêm lỗi (UTC) | `/db` Thành công | `/db` p50 / p95 / max | Phục hồi (`/db` `10x 2xx`) & ASG | `/health` Thành công | Tệp dữ liệu & Đầu ra Lambda |
| --- | --- | ---: | ---: | --- | ---: | --- |
| **Baseline (5 phút)** | `04:46–04:51Z` | **99.64%** (`277/278`, `1` 5xx, `0` timeout) | `570.1 / 1051.8 / 3689.3 ms` | `0` timeout · chia đều 2 AZ (`134/143`) | **100.00%** (`278/278`, `0` 5xx) | [baseline-5m-huy.csv](baseline-5m-huy.csv), [BASELINE-HUY](../minh-chung/BASELINE-HUY_20270101_dashboard.jpg) |
| **EXP-01 · Stop EC2 (`StopInstances`)** | `05:02:15Z` (`sc01-7c69698a`, `i-08b17aaaefa6a96a5` ở `1b`) | Toàn phiên **98.45%** (`380/386`, `3` 5xx + `3` net_err); 5p sau lỗi **97.82%** (`269/275`) | `574.9 / 1023.4 / 3840.3 ms` | HTTP `10x 2xx`: **`23.19s`** *(Tuần 3: `39.8s`, giảm **41.7%**)* · ASG thay máy `i-02bad2e8fc2b72534`: **`132.2s`** (`≤ 300s`) | **98.96%** (`382/386`, hồi phục `15.19s`) | [exp01-stop-ec2.csv](exp01-stop-ec2.csv), [exp01-lambda-inject.json](exp01-lambda-inject.json), [EXP-01_dashboard](../minh-chung/EXP-01_20270101-050215Z_dashboard.jpg), [EXP-01_asg](../minh-chung/EXP-01_asg-activity.jpg) |
| **EXP-02 · SSM Stop App (`event-tickets.service`)** | `05:14:41Z` (`sc02-345162b3`, `i-02bad2e8fc2b72534` ở `1b`) | Toàn phiên **98.71%** (`382/387`, `5` 5xx, **`0` timeout**); sau lỗi **98.18%** (`216/220`, `4` 5xx) | `576.5 / 1063.1 / 3589.9 ms` | HTTP `10x 2xx`: **`8.04s`** *(Tuần 3: `23.3s`, giảm **65.5%**)* · ELB đánh lỗi sau `21s` · ASG thay máy `i-09fb58b87f5d6517d`: **`102.0s`** (`≤ 300s`) | **98.97%** (`383/387`, `0` timeout, hồi phục `12.04s`) | [exp02-ssm-stop-app.csv](exp02-ssm-stop-app.csv), [exp02-lambda-inject.json](exp02-lambda-inject.json), [EXP-02_dashboard](../minh-chung/EXP-02_20270101-051441Z_dashboard.jpg), [EXP-02_asg](../minh-chung/EXP-02_asg-activity.jpg) |
| **EXP-03 · AZ Standby (`EnterStandby` + `ExitStandby`)** | Inject `05:22:09Z` (`sc03-77bb0f37`) · Rollback `05:25:27Z` (`sc03-3e04cf7d`) | Trong cửa sổ Standby: **100.00%** (`181/181`, **`0` lỗi**); toàn phiên **99.64%** (`273/274`, `0` timeout) | `571.9 / 1101.2 / 1420.5 ms` | Trong Standby: **`0s` gián đoạn** · Rollback về đủ `2/2 Healthy` cả 2 AZ (`ip-10-42-1-48` & `ip-10-42-2-192`) | **99.64%** (`273/274`, `0` timeout) | [exp03-az-standby.csv](exp03-az-standby.csv), [exp03-lambda-inject.json](exp03-lambda-inject.json), [exp03-lambda-rollback.json](exp03-lambda-rollback.json), [EXP-03_tg](../minh-chung/EXP-03_tg-standby-1az.jpg), [EXP-03_dashboard](../minh-chung/EXP-03_20270101-052209Z_dashboard.jpg) |

## So sánh hiệu quả tối ưu ALB Health Check (`15s → 5s`)

- **EXP-01 (Stop EC2):** thời gian phục hồi `/db` giảm từ **`39.8s` → `23.19s`** (**giảm 41.7%**); ASG thay máy nhanh hơn (`166.8s → 132.2s`); tỷ lệ 5p sau lỗi tăng từ `96.39% → 97.82%` (toàn phiên `98.45%`).
- **EXP-02 (SSM Stop App):** thời gian phục hồi `/db` giảm mạnh từ **`23.3s` → `8.04s`** (**giảm 65.5%**), duy trì **`0` timeout**; ELB phát hiện và kích hoạt ASG thay máy chỉ sau `21s` (`05:14:41Z → 05:15:02Z`), tổng thời gian thay máy giảm từ `192.3s → 102.0s`.
- **EXP-03 (AZ Standby):** trong toàn bộ 3 phút 18 giây Standby, `us-east-1a` gánh 100% lưu lượng với `/db = 100.00%` (`181/181`, `0` lỗi).

## Chi phí & Dọn dẹp cuối phiên

- **Ngân sách Learner Lab (`790881789221`):** **`Used $0.3 of $50`** (ghi nhận lúc `01/01/2027 12:37 UTC+7` sau khi xóa sạch stack `basic-chaos-week4` bằng CloudFormation Express mode và bấm `End Lab`; ảnh [BUDGET-HUY_learner-lab-final.png](../minh-chung/BUDGET-HUY_learner-lab-final.png), [CLEANUP-HUY_cfn-deleted-clean.jpg](../minh-chung/CLEANUP-HUY_cfn-deleted-clean.jpg)).
