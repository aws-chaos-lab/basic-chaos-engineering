# Végo trên AWS Learner Lab

[Ứng dụng Flask](web/app.py) · [Schema PostgreSQL](web/schema.sql) · [Migration DB](web/migration_v3.sql) · [Script EC2 user data](user-data.sh) · [Lambda kiểm tra mục tiêu](lambda_check_targets.py) · [Hạ tầng tuần 1](../tuan-01/tai-lieu/TRIEN-KHAI.md)

## 1. Chuẩn bị mạng, RDS và mật khẩu

1. Mở phiên Learner Lab, dùng `us-east-1` và triển khai lại stack mạng nếu đã dọn từ tuần 1. Lấy Outputs của stack hiện tại. Giữ `Project=basic-chaos-engineering` và `Owner=24110226-24110195` trên các tài nguyên hỗ trợ tag.
2. Mở **RDS → Databases → Create database → Standard create → PostgreSQL**. Chọn **Multi-AZ DB instance** có một standby và dùng lớp DB được lab cho phép. Cấu hình VPC tuần 1, DB subnet group và **chỉ** gắn SG DB. Chọn **Public access: No**. Đặt **Initial database name** là `eventtickets`, user ví dụ `ticketadmin`, chọn quản lý mật khẩu thủ công. Chờ trạng thái `Available` rồi lưu **Endpoint** kết nối, cổng `5432`.
3. Trong **Systems Manager → Parameter Store**, tạo tham số Standard loại **SecureString**, tên `/basic-chaos/event-tickets/db-password`, dùng khóa mặc định `alias/aws/ssm`. Nhập mật khẩu PostgreSQL từ bước trên trực tiếp trong Console. Script lấy mật khẩu bằng quyền của EC2. Hướng dẫn dùng tài khoản quản trị DB cho cả khởi tạo và demo trong lab. Tài khoản này có quyền rộng trong PostgreSQL.
4. Dùng dữ liệu giả khi thử form. ALB mở HTTP cho IP công cộng `/32` của máy thử như cấu hình tuần 1. Nếu dùng mạng khác khi quay demo, cập nhật `TesterCidr` của stack.

## 2. Đóng gói và tải mã lên S3

Dùng gói mã nguồn phiên bản `v1.0.0` ([web-v3.tar.gz](web-v3.tar.gz)) có sẵn. Nếu đã sửa mã nguồn, đóng gói lại từ thư mục `tuan-02` bằng PowerShell:

```powershell
tar -czf web-v3.tar.gz -C web app.py admin.py booking.py operations.py seatmap.py sessions.py schema.sql migration_v3.sql requirements.txt templates static
tar -tf web-v3.tar.gz
```

Tạo hoặc dùng bucket cùng tài khoản và Region, giữ **Block Public Access**, gắn tag và upload `web-v3.tar.gz` vào key `event-tickets/v1.0.0/web.tar.gz`. Bucket phải cho phép `LabInstanceProfile` đọc đối tượng qua quyền AWS có sẵn. Giữ đối tượng và tham số trong suốt phiên thử để EC2 thay thế có thể tự boot. Khi triển khai bản mới, dùng key mới và cập nhật phiên bản Launch Template.

## 3. Tạo Target Group, ALB và Auto Scaling Group

| Thành phần | Cấu hình |
| --- | --- |
| Target group | Target type **Instances**, VPC tuần 1, HTTP `8080`, health check HTTP `/health`, success code `200`. Có thể bắt đầu với interval 15 giây, timeout 5 giây, healthy và unhealthy threshold đều 2. |
| ALB | **Internet-facing**, IPv4, chọn cả hai subnet Public, dùng SG ALB. Listener HTTP `80` forward đến target group. |
| Launch Template | Amazon Linux 2023 **x86_64**, bản chuẩn, `t3.micro` hoặc cỡ micro được lab cho phép. Root EBS `8 GiB gp3`, **Delete on termination**. Chọn SG ứng dụng, yêu cầu IMDSv2, dùng `LabInstanceProfile` trong **Advanced details**, để ASG chọn subnet. Không cần key pair vì quản trị qua SSM. |
| ASG | Dùng phiên bản Launch Template đã sửa, chọn hai subnet Public và gắn target group. Đặt min/desired/max `2/2/3`. Bật **Elastic Load Balancing health checks**. Bắt đầu với grace period 300 giây và đối chiếu thời gian bootstrap thực tế trước khi đo. |

1. Tạo target group trước và bỏ qua đăng ký instance thủ công. Tạo ALB và listener, sau đó tạo Launch Template.
2. Trong **User data**, dán [user-data.sh](user-data.sh) sau khi thay `APP_ARTIFACT`, `DB_HOST` và các giá trị khác nếu bạn đã đặt khác ở bước 1. Dán nội dung dạng văn bản, không đánh dấu đã mã hóa base64. Launch Template gắn tag cho instance và volume. Tại ASG, đặt tag lan truyền đến instance và cấu hình group metrics nếu dùng dashboard tuần 3.
3. Tạo ASG. Đợi hai instance vào `InService`, mỗi AZ có một target khỏe. Script cài Gunicorn, dùng chứng chỉ CA của RDS để kiểm tra TLS, lấy mật khẩu từ Parameter Store vào file cục bộ chỉ root và nhóm dịch vụ đọc được, rồi chạy ứng dụng ở cổng 8080. Dùng SSM để quản trị.

## 4. Khởi tạo dữ liệu một lần

Mở **Systems Manager → Run Command → Run command**, chọn `AWS-RunShellScript`, chỉ chọn **một** EC2 thuộc ASG rồi thực thi:

```bash
systemd-run --wait --pipe --collect \
  --working-directory=/opt/event-tickets \
  -p User=eventtickets -p Group=eventtickets \
  -p EnvironmentFile=/etc/event-tickets/app.env \
  /opt/event-tickets/.venv/bin/flask --app app init-db
```

Lệnh tạo hoặc nâng cấp bảng và khởi tạo sáu sự kiện mẫu. **Đêm nhạc Tần Số** có hai suất để thử cùng vị trí ghế. Schema và seed có thể áp dụng lại. Script migration gắn mỗi sự kiện cũ với một suất chính, giữ mã tra cứu và phát mã soát riêng cho từng vé cũ. App trên cả hai EC2 dùng chung RDS. EC2 thay thế chỉ cần cài app và kết nối vào DB đã khởi tạo.

Khi nâng cấp lên bản phát hành mã nguồn `v1.0.0`, lưu phiên bản Launch Template và chụp snapshot RDS trước. Dừng nhận lưu lượng đặt vé của bản cũ, để các lượt giữ 5 phút hết hạn, rồi chạy `init-db` bằng gói mã nguồn `v1.0.0` trước khi đưa target mới vào listener. Kiểm tra vé cũ và một đơn mới trước khi mở lại. Nếu cần quay về bản cũ, dùng Launch Template trước đó và DB từ snapshot trước nâng cấp. Giữ bản DB mới riêng để đối chiếu những đơn phát sinh sau khi mở lại.

## 5. Kiểm tra và lưu minh chứng

```powershell
$week2Alb = 'http://<DNS-cua-ALB>'
curl.exe -i "$week2Alb/health"
curl.exe -i "$week2Alb/db"
```

- Trước khi khởi tạo dữ liệu, `/health` có thể trả 200 trong khi `/db` trả 503. Sau khi khởi tạo, kiểm tra cả hai trả 200. Dùng header `X-App-Instance` để xác định máy phục vụ request.
- Mở DNS của ALB. Đặt một vé miễn phí **Cloud Lab Day** và thử thanh toán mô phỏng thất bại rồi thành công với **Đêm nhạc Tần Số**. Dùng cùng một vị trí ghế ở hai suất rồi thử đặt lại vị trí đó trong suất đã giữ. Soát QR tại cổng nội bộ và xuất CSV đúng suất. Tra cứu lại mã qua ALB.
- Lưu một mã xác nhận, để ASG thay một EC2 trong phiên kiểm thử rồi tra cứu lại qua ALB. Xác minh target trở lại khỏe ở hai AZ, tồn kho vẫn đúng và mã xác nhận cũ dùng được.
- **Kiểm tra Lambda với `LabRole` (chế độ chỉ đọc)**: Mở **Lambda → Create function → Author from scratch**, chọn runtime **Python 3.12**, mục **Execution role** chọn **Use an existing role → `LabRole`**. Dán nội dung [lambda_check_targets.py](lambda_check_targets.py) vào `lambda_function.py`, bấm **Deploy**, rồi chạy **Test** với payload JSON:

```json
{
  "asg_name": "<tên-ASG>",
  "db_identifier": "<tên-RDS-instance>",
  "project": "basic-chaos-engineering",
  "owner": "24110226-24110195"
}
```

Xác nhận kết quả trả về `ready: true`, đúng `account_id`, `region: "us-east-1"`, hai EC2 `Online` trong SSM ở hai AZ khác nhau và RDS `multi_az: true`, `publicly_accessible: false`.
- Chụp Target Group với hai target `healthy` ở hai AZ, ASG `2 InService`, RDS Multi-AZ `Available`, SSM Run Command thành công, kết quả chạy Lambda chỉ đọc và trang xác nhận vé qua DNS ALB. Ghi Region, Account ID và thời điểm theo yêu cầu môn học.
- Nếu EC2 chưa khỏe, qua SSM kiểm tra `sudo tail -n 80 /var/log/cloud-init-output.log`, `sudo systemctl status event-tickets` và `sudo journalctl -u event-tickets -n 80 --no-pager`. Nếu log báo `AccessDenied` ở S3 hoặc Parameter Store, kiểm tra chính xác bucket/key, tên tham số, Region và quyền đọc của profile Learner Lab. Nếu lab chặn quyền cần thiết, lưu lỗi và trao đổi với GVHD để lấy cách cấp cấu hình được lab hỗ trợ.
- Nếu web trả 503 ở lần chạy đầu, kiểm tra lệnh `init-db`, endpoint RDS và SG `APP → DB:5432`. Lỗi 503 trong lúc DB bị gián đoạn là số liệu đưa vào thử nghiệm tuần 3.
- Trong [worklog](../WORKLOG.md), ghi phần AI đã hỗ trợ viết mã, script và tài liệu, cùng các cấu hình và luồng mà nhóm đã tự chạy để kiểm tra.

Cuối phiên lưu minh chứng và Git commit, sau đó dọn ASG trước để EC2 không tự sinh lại. Kiểm tra EC2/EBS, xóa listener/ALB, target group và hàm Lambda thử nghiệm, xử lý RDS và snapshot theo nhu cầu lưu dữ liệu thử, dọn Launch Template, tham số và artifact của nhóm khi không còn sử dụng. Ghi tài nguyên giữ lại và chi phí. Xóa stack mạng sau khi đã gỡ các thành phần dùng VPC.

## Chạy web trên máy cá nhân

Tạo database PostgreSQL rỗng, dành riêng để thử. Từ `tuan-02/web`, chạy ví dụ sau bằng PowerShell và sửa tên DB/user theo cài đặt của máy:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PGHOST = '127.0.0.1'
$env:PGPORT = '5432'
$env:PGDATABASE = 'eventtickets'
$env:PGUSER = 'ticketadmin'
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host 'Password PostgreSQL' -AsSecureString)).Password
.\.venv\Scripts\python.exe -m flask --app app init-db
.\.venv\Scripts\python.exe -m flask --app app run --port 8080
```

Mở `http://127.0.0.1:8080`. Lệnh Flask dùng cho thử local. Trên EC2 script chạy Gunicorn qua systemd.

### Quản trị và nhập sơ đồ trên máy cá nhân

Trong cửa sổ PowerShell riêng, cấu hình lại cùng các biến PostgreSQL như trên và chạy tiến trình quản trị trên loopback:

```powershell
$env:TICKETS_SECRET_KEY = & .\.venv\Scripts\python.exe -c 'import secrets; print(secrets.token_urlsafe(48))'
$env:TICKETS_ADMIN_PASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host 'Mật khẩu quản trị demo' -AsSecureString)).Password
$env:TICKETS_CHECKIN_PASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host 'Mật khẩu nhân viên soát vé' -AsSecureString)).Password
.\.venv\Scripts\python.exe -m flask --app app run --host 127.0.0.1 --port 8081
```

1. Vào [trang quản trị local](http://127.0.0.1:8081/admin/). Tạo sự kiện, nhập thông tin, đặt hạng vé và thêm câu hỏi tùy hoạt động. Câu hỏi nhiều lựa chọn dùng một phương án mỗi dòng.
2. Chọn **Chọn ghế**, tải [ảnh sơ đồ mẫu](web/static/sample-seatmap.png) lên và thiết lập mã khu, hạng vé. Kéo vùng quét riêng cho cụm trái và cụm phải, mỗi cụm có 36 ký hiệu ghế. Thông số mẫu là 12–32 px.
3. Bấm **Nhận diện ghế**. Sửa điểm, khu, hàng hoặc số ghế trong **Chỉnh sửa ghế**. Dùng **Đặt ghế thủ công** để thêm điểm thiếu hoặc **Di chuyển ghế** để kéo ghế về đúng tâm. Đánh dấu đã duyệt và bấm **Mở nhận đặt vé**. Kiểm tra bản công khai tại cổng 8080.
4. Dùng ảnh PNG/JPEG tối đa 5 MB và 4 triệu pixel. Thuật toán phù hợp nhất với ký hiệu ghế tách rời, tối trên nền sáng và xếp theo hàng ngang. Sơ đồ có ký hiệu dính nhau, nghiêng hoặc nhiều chữ cần hiệu chỉnh thủ công. Hệ thống lấy khu và hạng vé từ cấu hình quản trị.
5. Dùng **Đánh số và gán hạng theo khu hoặc hàng** để chỉnh nhiều ghế. Với lối đi trong một hàng, chọn ghế nằm ngay bên trái lối đi và đánh dấu **Có lối đi sau ghế này**. Khách sẽ được gợi ý ghế cùng khu, hàng và hạng với khoảng ngắt phù hợp.
6. Vào **Quản lý suất và đơn** để đặt giờ bán, giá, sức chứa hoặc ghế chặn của từng suất. Đơn có thể hủy trước lúc suất bắt đầu khi toàn bộ vé còn chưa check-in. CSV và bộ đếm hiển thị theo suất. Nhân viên có thể quét camera trên loopback hoặc nhập mã của từng vé.

### Quản trị trong lab qua SSM

Giữ dịch vụ web ALB ở cổng 8080 với cấu hình mặc định. Trên một EC2, tạo file `/etc/event-tickets/admin.env` với `TICKETS_SECRET_KEY`, `TICKETS_ADMIN_PASSWORD` và `TICKETS_CHECKIN_PASSWORD` từ phiên SSM tương tác. Đặt quyền `0640`, chủ sở hữu `root:eventtickets` và dùng chuỗi riêng cho từng giá trị. Chạy một dịch vụ nội bộ chỉ lắng nghe loopback:

```bash
sudo systemd-run --unit=event-tickets-admin --collect \
  --working-directory=/opt/event-tickets \
  -p User=eventtickets -p Group=eventtickets \
  -p EnvironmentFile=/etc/event-tickets/app.env \
  -p EnvironmentFile=/etc/event-tickets/admin.env \
  /opt/event-tickets/.venv/bin/gunicorn --bind 127.0.0.1:8081 --workers 1 app:app
```

Từ máy cá nhân có AWS CLI và Session Manager plugin, chuyển tiếp cổng 8081 tới EC2 đó rồi truy cập [trang quản trị local](http://127.0.0.1:8081/admin/). Hai ứng dụng đọc và ghi cùng RDS. [AWS Session Manager](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-sessions-start.html#sessions-start-port-forwarding)

```powershell
aws ssm start-session --region us-east-1 --target 'i-THAY-BANG-ID-EC2' --document-name AWS-StartPortForwardingSession --parameters 'portNumber=8081,localPortNumber=8081'
```

### Kiểm thử và tham khảo

Từ `tuan-02/web`, trỏ biến PostgreSQL vào DB dùng thử và chạy `.\.venv\Scripts\python.exe -m unittest -v test_booking`. Bộ kiểm thử dùng schema riêng và dọn schema sau khi chạy. PostgreSQL khóa dòng suất trong các giao dịch ghi tồn kho hoặc soát vé. API trả `409` khi ghế hoặc số lượng đã đổi, `402` khi mô phỏng thanh toán thất bại và `503` khi kết nối cơ sở dữ liệu bị gián đoạn. Lượt giữ tự hết hạn sau 5 phút hoặc khi suất bắt đầu, tùy thời điểm nào đến trước.

Luồng hạng vé và câu hỏi tham khảo [Ticketbox](https://static.ticketbox.vn/static-page/landingpages/vba-quychehoatdong-v2/docs/quy-che-hoat-dong.pdf#page=12). Sơ đồ tương tác tham khảo [Ticketmaster](https://help.ticketmaster.com/hc/en-us/articles/9786899270545-What-is-the-interactive-seat-map-and-how-do-I-use-it) và [Eventbrite](https://www.eventbrite.com/features/reserved-seating/). Cơ chế giữ chỗ có thời hạn tham khảo [Seats.io](https://docs.seats.io/docs/api/hold-tokens/).

Tham khảo [AWS về EC2 user data](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/user-data.html), [AWS về ELB health checks cho ASG](https://docs.aws.amazon.com/autoscaling/ec2/userguide/attach-load-balancer-asg.html) và [AWS về TLS với RDS PostgreSQL](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Concepts.General.SSL.html).
