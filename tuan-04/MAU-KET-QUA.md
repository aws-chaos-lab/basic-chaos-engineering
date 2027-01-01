# Kết quả chạy chính thức và chi phí cuối đợt — Tuần 4

- **Nhóm thực hiện (`Owner`):** `24110226-24110195` (Phạm Quốc Huy `24110226` · Phan Tiến Đạt `24110195`)
- **Vùng triển khai:** `us-east-1` · **Tag dự án:** `Project=basic-chaos-engineering`
- **Cấu hình hạ tầng chính thức:** [ha-tang/full-stack.yaml](ha-tang/full-stack.yaml) — ALB Target Group health check `5s / 4s / 2`, ASG `2/2/3` (`t3.micro`, 2 AZ), RDS PostgreSQL Multi-AZ (`db.t4g.micro`, `20 GiB gp3`), Végo `v1.1.1`.
- **Git commit trước khi chạy:** `95e5f39` (Đạt · `04–05`) / `04dce23` (Huy · `01–03`)

## Tổng hợp 5 thí nghiệm chính thức

| ID | Kịch bản | Giả thuyết và ngưỡng đã chốt | Tỷ lệ 2xx và p95 trước/trong/sau (`/db`) | Thời gian phục hồi | Kết luận và bài học | Minh chứng |
| --- | --- | --- | --- | --- | --- | --- |
| 01 | Stop EC2 (Lambda `StopInstances`) | Target còn lại nhận tải; `/db` đạt `≥ 99%` trong 5p sau lỗi (nhờ health check `5s/4s/2`); ASG về đủ `2/2 Healthy` trong `≤ 5 phút`. | Toàn phiên `98.45%` (`380/386`, `3` 5xx + `3` net_err); 5p sau lỗi `97.82%` (`269/275`); p50 `574.9ms` / p95 `1023.4ms` | HTTP `10x 2xx`: **`23.19s`** *(Tuần 3: `39.8s`)* · ASG `2/2`: **`132.2s`** | **CẢI THIỆN RÕ (Đạt ASG `< 5p`, `/db` sát ngưỡng):** Hạ HC `15s → 5s` giảm **41.7%** thời gian phục hồi `/db` (`39.8s → 23.19s`), ASG thay máy nhanh hơn (`166.8s → 132.2s`). | `EXP-01_20270101-050215Z_dashboard.jpg`, `EXP-01_asg-activity.jpg`, `exp01-stop-ec2.csv`, `exp01-lambda-inject.json` |
| 02 | SSM Stop App (`event-tickets.service`) | ALB loại target lỗi (ELB health check), ASG thay máy trong `≤ 5 phút`; `/db` đạt `≥ 99%` trong 5p sau lỗi, `0` timeout. | Toàn phiên `98.71%` (`382/387`, `5` 5xx, **`0` timeout**); sau lỗi `98.18%` (`216/220`, `4` 5xx); p50 `576.5ms` / p95 `1063.1ms` | HTTP `10x 2xx`: **`8.04s`** *(Tuần 3: `23.3s`)* · ASG `2/2`: **`102.0s`** | **CẢI THIỆN MẠNH (Đạt `0` timeout & ASG `< 5p`):** Hạ HC `15s → 5s` giảm **65.5%** thời gian phục hồi `/db` (`23.3s → 8.04s`), ELB đánh lỗi sau `21s`, ASG thay máy nhanh gần gấp đôi Tuần 3 (`192.3s → 102.0s`). | `EXP-02_20270101-051441Z_dashboard.jpg`, `EXP-02_asg-activity.jpg`, `exp02-ssm-stop-app.csv`, `exp02-lambda-inject.json` |
| 03 | Mất tầng ứng dụng 1 AZ (ASG `EnterStandby` 2 phút) | `/db` đạt `≥ 99%` trong 2 phút Standby (ghi riêng lúc drain); sau `ExitStandby` cân bằng lại `2/2` ở 2 AZ. | Trong Standby **`100.00%`** (`181/181`, **`0` lỗi**); toàn phiên `99.64%` (`273/274`, `0` timeout); p50 `571.9ms` / p95 `1101.2ms` | Trong Standby: **`0s` gián đoạn** · Rollback về `2/2` ở 2 AZ OK | **ĐẠT:** `us-east-1a` gánh 100% tải suốt 3p18s Standby không rớt request nào; sau `ExitStandby` cân bằng lại 2 AZ. *(Giới hạn: không mô phỏng mất mạng/RDS vật lý toàn AZ.)* | `EXP-03_20270101-052209Z_dashboard.jpg`, `EXP-03_tg-standby-1az.jpg`, `exp03-az-standby.csv`, `exp03-lambda-inject.json`, `exp03-lambda-rollback.json` |
| 04 | RDS Multi-AZ Failover (`ForceFailover`) | `/db` phục hồi trong `≤ 180s`, `/health` vẫn phản hồi qua ALB; giữ nguyên vé cũ, tạo vé mới & idempotency không trùng vé. | Toàn phiên `98.94%` (`1030/1041`); trước `100%` (`593ms`) / trong `42/53` (`849ms`) / sau `100%` (`958/958`, `615ms`) | HTTP `10x 2xx`: **`30.42s`** · RDS Event: **`34s`** | **ĐẠT:** `/db` tự hồi phục nhanh (`30.42s ≤ 180s`), `/health` `99.90%`, bảo toàn vé cũ & idempotency đặt vé mới. | `EXP-04_20261231-151900Z_dashboard.png`, `EXP-04_rds-events.png`, `exp04-rds-failover.csv`, `exp04-lambda-inject.json`, `exp04-lambda-status.json` |
| 05 | SSM `slow-db.json` (TTL `120s`, `pg_sleep(2)`) | `/db` trên EC2 tác động trả lỗi kiểm soát (`503`/timeout) có log nhận diện; `/health` và EC2 còn lại khỏe; p95 phục hồi sau TTL/rollback. | Trong lỗi `30/61` (`31` lỗi `503` trên 1 EC2, p95 `2102ms`); sau TTL `99.66%` (`0` lỗi `503`, p95 `639ms`); `/health` trong lỗi `100%` (`61/61`, `0` 5xx) | Phục hồi TTL: **`121.58s`** *(khớp `120s`)* + Rollback SSM OK | **ĐẠT:** Lỗi `503` (`sqlstate=57014`) cô lập trên đúng 1 EC2, `/health` không bị kéo sập, tự hồi phục theo TTL và rollback sạch. | `EXP-05_20261231-163712Z_dashboard.png`, `exp05-ssm-slow-db.csv`, `exp05-lambda-inject.json`, `exp05-lambda-rollback.json`, `exp05-app-journalctl.log` |

---

## Phiên chạy EXP-01 — Stop EC2 (`StopInstances`)

- **Người thực hiện / UTC / Region / Account / Commit:** Phạm Quốc Huy (`24110226`) · `2027-01-01T05:02:15Z` · `us-east-1` · `790881789221` · `04dce23`
- **Mục tiêu, AZ & trạng thái đầu phiên:** EC2 `i-08b17aaaefa6a96a5` (`ip-10-42-2-205.ec2.internal`) tại `us-east-1b` · ASG `2/2/3` (`2/2 InService`), ALB `2/2 Healthy` (`5s/4s/2`), RDS Multi-AZ `Available`.
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** `/db` `≥ 99%` trong 5p sau lỗi, ASG thay máy về đủ `2/2 Healthy` `< 300s`. Dừng ngay nếu `0` target khỏe hoặc vượt `300s`.
- **Timeline (UTC):** Baseline `04:46–04:51Z` (`/health 100%`, `/db 99.64%`) → Tiêm lỗi `05:02:15Z` (`run_id`: `sc01-7c69698a`, `status: stopped`) → Phục hồi `/health` `15.19s`, `/db` `10x 2xx`: **`23.19s`** → ASG Terminate/Launch `i-02bad2e8fc2b72534` lúc `05:03:07Z` → Máy mới (`ip-10-42-2-57.ec2.internal`) phục vụ request đầu lúc `05:04:27Z` (**`132.2s`**) → Kết thúc `05:07:55Z`.
- **Số liệu đo (`exp01-stop-ec2.csv`):** Tổng req `386` · `2xx`: `380` (`98.45%`; 5p sau lỗi `269/275 = 97.82%`) · `5xx`: `3` · NetErr/Timeout: `3` · p50/p95/max: `574.9 / 1023.4 / 3840.3 ms` · Target khỏe min: `1/2`.
- **Kết luận, bài học & minh chứng:** **Cải thiện rõ so với Tuần 3 (`15s` interval: `39.8s` / `96.39%`)** — thời gian phục hồi `/db` giảm **41.7%** (`23.19s`), ASG thay máy chỉ `132.2s` (`< 300s`). Lưu tại [exp01-lambda-inject.json](ket-qua/exp01-lambda-inject.json), [EXP-01_20270101-050215Z_dashboard.jpg](minh-chung/EXP-01_20270101-050215Z_dashboard.jpg), [EXP-01_asg-activity.jpg](minh-chung/EXP-01_asg-activity.jpg).

## Phiên chạy EXP-02 — SSM Stop App (`event-tickets.service`)

- **Người thực hiện / UTC / Region / Account / Commit:** Phạm Quốc Huy (`24110226`) · `2027-01-01T05:14:41Z` · `us-east-1` · `790881789221` · `04dce23`
- **Mục tiêu, AZ & trạng thái đầu phiên:** EC2 `i-02bad2e8fc2b72534` (`ip-10-42-2-57.ec2.internal`) tại `us-east-1b` · OS sống, dừng `event-tickets.service` qua SSM (`CommandId`: `591be5c0-8af6-487e-8c13-c8ebaeb6db34`).
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** ALB loại target lỗi (ELB health check), ASG thay máy `< 300s`, `/db` `≥ 99%` trong 5p sau lỗi, `0` timeout. Dừng ngay nếu `0` target khỏe hoặc vượt `300s`.
- **Timeline (UTC):** Tiêm lỗi `05:14:41Z` (`run_id`: `sc02-345162b3`) → Phục hồi `/db` `10x 2xx`: **`8.04s`** → ELB đánh `Unhealthy` & ASG Terminate/Launch `i-09fb58b87f5d6517d` lúc `05:15:02Z` (sau `21s`) → Máy mới (`ip-10-42-2-192.ec2.internal`) nhận traffic lúc `05:16:23Z` (**`102.0s`**) → Kết thúc `05:18:38Z`.
- **Số liệu đo (`exp02-ssm-stop-app.csv`):** Tổng req `387` · `2xx`: `382` (`98.71%`; sau lỗi `216/220 = 98.18%`) · `5xx`: `5` (sau lỗi `4`) · Timeout: **`0`** · p50/p95/max: `576.5 / 1063.1 / 3589.9 ms`.
- **Kết luận, bài học & minh chứng:** **Cải thiện vượt trội so với Tuần 3 (`15s` interval: `23.3s` / `96.50%`)** — phục hồi `/db` giảm **65.5%** xuống chỉ **`8.04s`**, **`0` timeout**, ASG thay máy `102.0s` (nhanh gần gấp đôi Tuần 3 `192.3s`). Lưu tại [exp02-lambda-inject.json](ket-qua/exp02-lambda-inject.json), [EXP-02_20270101-051441Z_dashboard.jpg](minh-chung/EXP-02_20270101-051441Z_dashboard.jpg), [EXP-02_asg-activity.jpg](minh-chung/EXP-02_asg-activity.jpg).

## Phiên chạy EXP-03 — Mô phỏng mất tầng ứng dụng 1 AZ (ASG `EnterStandby` 2 phút)

- **Người thực hiện / UTC / Region / Account / Commit:** Phạm Quốc Huy (`24110226`) · `2027-01-01T05:22:09Z` · `us-east-1` · `790881789221` · `04dce23`
- **Mục tiêu, AZ & trạng thái đầu phiên:** EC2 `i-09fb58b87f5d6517d` (`ip-10-42-2-192.ec2.internal`) tại `us-east-1b` · Máy sống sót `i-0f79e464221ef00c7` (`ip-10-42-1-48.ec2.internal`) tại `us-east-1a` · ASG `Min=2, Desired=2, Max=3`.
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** `/db` `≥ 99%` trong 2 phút Standby (ghi riêng lúc drain), rollback `ExitStandby` trả về `2/2` ở 2 AZ. *Giới hạn:* chỉ mô phỏng mất tầng ứng dụng ở 1 AZ, không mô phỏng sự cố mạng/RDS toàn AZ vật lý.
- **Timeline (UTC):** `EnterStandby` `05:22:09Z` (`run_id: sc03-77bb0f37`, `temporary_min: 1`) → Giữ Standby `3p18s` (Target Group chỉ còn 1 target `us-east-1a`) → `ExitStandby` `05:25:27Z` (`run_id: sc03-3e04cf7d`, `restored_min: 2, restored_desired: 2`) → Xác minh cân bằng lại `2/2 Healthy` cả `1a` & `1b`.
- **Số liệu đo (`exp03-az-standby.csv`):** Trong Standby `/db` **`100.00%` (`181/181`, `0` lỗi)** · Toàn phiên `274` req · `2xx`: `273` (`99.64%`) · `5xx`: `1` (thoáng lúc đăng ký lại `05:26:15Z`) · Timeout: **`0`** · p50/p95/max: `571.9 / 1101.2 / 1420.5 ms`.
- **Kết luận, bài học & minh chứng:** **ĐẠT** — `us-east-1a` gánh 100% tải mượt mà suốt thời gian Standby. Lưu tại [exp03-lambda-inject.json](ket-qua/exp03-lambda-inject.json), [exp03-lambda-rollback.json](ket-qua/exp03-lambda-rollback.json), [EXP-03_tg-standby-1az.jpg](minh-chung/EXP-03_tg-standby-1az.jpg), [EXP-03_20270101-052209Z_dashboard.jpg](minh-chung/EXP-03_20270101-052209Z_dashboard.jpg).

## Phiên chạy EXP-04 — RDS Multi-AZ Failover (`ForceFailover=True`)

- **Người thực hiện / UTC / Region / Account / Commit:** Phan Tiến Đạt (`24110195`) · `2026-12-31T15:19:00Z` · `us-east-1` · `431074622277` · `95e5f39`
- **Mục tiêu, AZ & trạng thái đầu phiên:** RDS `basic-chaos-pg` Multi-AZ (VPC `vpc-01acbcde7c8f166b1`, Primary AZ: `us-east-1a` → Standby AZ: `us-east-1b`), ASG `2/2 Healthy` (`5s/4s/2`).
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** `/db` phục hồi `≤ 180s`, `/health` giữ `200`, tra cứu được vé cũ, tạo vé mới & gửi lặp idempotent không tạo vé trùng. Không tiêm lỗi khác khi failover đang chạy.
- **Timeline (UTC):** Baseline `15:02–15:07Z` (`0` 5xx) → `ForceFailover` `15:19:00Z` (`run_id: sc04-d06656d2`) → RDS Event `15:19:13Z` started / `15:19:37Z` restarted / `15:19:47Z` completed (`34s`) → Phục hồi HTTP `10x 2xx`: **`30.42s`** → Xác minh `status` `15:24:29Z` (`primary_az: us-east-1b`, `available`) & kiểm tra dữ liệu vé OK.
- **Số liệu đo (`exp04-rds-failover.csv`):** `/health` **`99.90%`** (`1041/1042`) · `/db` **`98.94%`** (`2xx`: `1030`, `503`: `9`, `net_err`: `2`, p95 trước/trong/sau: `593.4 / 849.3 / 614.7 ms`; sau `15:20Z` đạt `958/958 = 100%`) · Vé cũ trước lỗi: tra cứu OK · Vé mới sau failover: ghi DB & idempotency OK.
- **Kết luận, bài học & minh chứng:** **ĐẠT** (rất ổn định so với Tuần 3 `22.2s`). Đầu ra Lambda & RDS Events lưu tại [exp04-lambda-inject.json](ket-qua/exp04-lambda-inject.json), [exp04-lambda-status.json](ket-qua/exp04-lambda-status.json); ảnh [EXP-04_20261231-151900Z_dashboard.png](minh-chung/EXP-04_20261231-151900Z_dashboard.png), [EXP-04_rds-events.png](minh-chung/EXP-04_rds-events.png).

## Phiên chạy EXP-05 — Truy vấn DB chậm có TTL (SSM `slow-db.json`)

- **Người thực hiện / UTC / Region / Account / Commit:** Phan Tiến Đạt (`24110195`) · `2026-12-31T16:37:12Z` · `us-east-1` · `431074622277` · `95e5f39`
- **Mục tiêu, AZ & trạng thái đầu phiên:** EC2 `i-025704368866d7d30` (`ip-10-42-2-128.ec2.internal`) tại `us-east-1b` · `sleep_seconds=2`, `ttl_seconds=120` · SSM Inject `CommandId`: `a642305e-4494-42a2-b123-afe1e4bb0e7e` · SSM Rollback `CommandId`: `86ecc7d7-8013-4f40-a009-fc2fc63f0a2c`.
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** `/db` trên EC2 tác động trả lỗi kiểm soát (`503`/timeout) có log nhận diện; `/health` và EC2 còn lại giữ ổn định; p95 phục hồi sau TTL/rollback.
- **Timeline (UTC):** Bật `slow-db.json` `16:37:12Z` (`run_id: sc05-cb5e378f`, `expires_utc: 16:39:13Z`) → Triệu chứng `503`/p95 tăng `16:37:15Z–16:39:12Z` → Hết TTL tự hồi phục ở **`121.58s`** → Chạy Rollback chủ động `16:43:39Z` (`run_id: sc05-bf9aa30f`) xác nhận xóa sạch file & p95 về nền `639.0 ms`. *(File CSV chứa 2 lượt chạy liên tiếp do lượt đầu chưa ghi hình demo.)*
- **Số liệu đo (`exp05-ssm-slow-db.csv`):** `/health` trong cửa sổ lỗi: **`0` lỗi `5xx` (`61/61 = 100%`, p95 `575.7 ms`)** · `/db` trong lỗi: `31` lỗi `503` chỉ trên `ip-10-42-2-128.ec2.internal`, p95 trong lỗi `2101.7 ms`, p95 sau phục hồi `639.0 ms` (`0` lỗi `503`) · Thời gian tự phục hồi: **`121.58s`**.
- **Kết luận, bài học & minh chứng:** **ĐẠT** (khớp sát `TTL 120s`, cô lập hoàn toàn `/health` và AZ còn lại). Lưu đầy đủ [exp05-lambda-inject.json](ket-qua/exp05-lambda-inject.json), [exp05-lambda-rollback.json](ket-qua/exp05-lambda-rollback.json), [exp05-app-journalctl.log](ket-qua/exp05-app-journalctl.log) (`sqlstate=57014 slow_query_injected=true`) và ảnh [EXP-05_20261231-163712Z_dashboard.png](minh-chung/EXP-05_20261231-163712Z_dashboard.png).

---

## Chi phí cuối đợt (AWS Learner Lab)

| Dịch vụ | Nguồn số liệu và kỳ đo | Chi phí (USD) | Ghi chú |
| --- | --- | ---: | --- |
| EC2 (`t3.micro` × 2–3) và EBS (`gp3` 8 GiB) | Learner Lab Budget (gộp toàn đợt Tuần 1–4) | `~$0.10` | Tắt/xóa cuối mỗi phiên lab |
| ALB (`basic-chaos-alb`) | Learner Lab Budget (gộp toàn đợt Tuần 1–4) | `~$0.15` | Không dùng NAT Gateway |
| RDS Multi-AZ (`db.t4g.micro`, `20 GiB gp3`) và snapshot | Learner Lab Budget (gộp toàn đợt Tuần 1–4) | `~$0.30` | `DeletionPolicy: Delete`, `0` snapshot sót |
| CloudWatch, Lambda, SSM, S3 và tài nguyên khác | Learner Lab Budget (gộp toàn đợt Tuần 1–4) | `~$0.05` | `MonitoringInterval: 0`, không dùng AWS FIS |
| **Tổng chi phí thực tế (Learner Lab — cả 2 tài khoản)** | **Mục `Used $X of $50` chụp lúc `01/01/2027 00:20 & 12:37 UTC+7`** | **`$0.60 / $100`** | Huy `$0.3 / $50` + Đạt `$0.3 / $50` *(kèm ảnh ngân sách & kiểm kê trống)* |

- **Tài khoản Lab Huy (`7908-8178-9221`):** **`Used $0.3 of $50`** (chụp lúc `01/01/2027 12:37 UTC+7` sau khi xóa sạch stack `basic-chaos-week4` bằng Express mode & `End Lab`; ảnh [BUDGET-HUY_learner-lab-final.png](minh-chung/BUDGET-HUY_learner-lab-final.png), [CLEANUP-HUY_cfn-deleted-clean.jpg](minh-chung/CLEANUP-HUY_cfn-deleted-clean.jpg)).
- **Tài khoản Lab Đạt (`4310-7462-2277`):** `Used $0.3 of $50` (chụp lúc `01/01/2027 00:20 UTC+7` trên trang Learner Lab sau khi `DELETE_COMPLETE` & `End Lab`; lưu ý Learner Lab có độ trễ cập nhật số dư ngắn; ảnh [BUDGET-DAT_learner-lab-final.png](minh-chung/BUDGET-DAT_learner-lab-final.png), [CLEANUP-DAT_cfn-delete-complete.png](minh-chung/CLEANUP-DAT_cfn-delete-complete.png), `CLEANUP-DAT_resources-empty1..3.png`).
- **Kiểm kê tài nguyên sau dọn:** CloudFormation `DELETE_COMPLETE`, EC2 Instances/Volumes/EIPs = `0`, RDS Instances/Snapshots = `0`, ALB/Target Groups = `0`, CloudWatch Dashboard & Lambda thử nghiệm đã xóa sạch.
