# Végo trên AWS Learner Lab

[Ứng dụng Flask](web/app.py) · [Schema PostgreSQL](web/schema.sql) · [Migration DB](web/migration_v3.sql) · [Script EC2 user data](user-data.sh) · [Lambda kiểm tra mục tiêu](lambda_check_targets.py) · [Hạ tầng tuần 1](../tuan-01/tai-lieu/TRIEN-KHAI.md)

## 1. Chuẩn bị mạng, RDS và mật khẩu

1. Mở phiên Learner Lab, dùng `us-east-1` và triển khai lại stack mạng nếu đã dọn từ tuần 1. Lấy Outputs của stack hiện tại. Giữ `Project=basic-chaos-engineering` và `Owner=24110226-24110195` trên các tài nguyên hỗ trợ tag.
2. Mở **RDS → Databases → Create database → Standard create → PostgreSQL**. Chọn **Multi-AZ DB instance** có một standby và dùng lớp DB được lab cho phép. Cấu hình VPC tuần 1, DB subnet group và **chỉ** gắn SG DB. Chọn **Public access: No**. Đặt **Initial database name** là `eventtickets`, user ví dụ `ticketadmin`, chọn quản lý mật khẩu thủ công. Chờ trạng thái `Available` rồi lưu **Endpoint** kết nối, cổng `5432`.
3. Trong **Systems Manager → Parameter Store**, tạo tham số Standard loại **SecureString**, tên `/basic-chaos/event-tickets/db-password`, dùng khóa mặc định `alias/aws/ssm`. Nhập mật khẩu PostgreSQL từ bước trên trực tiếp trong Console. Script lấy mật khẩu bằng quyền của EC2. Hướng dẫn dùng tài khoản quản trị DB cho cả khởi tạo và demo trong lab. Tài khoản này có quyền rộng trong PostgreSQL.
4. Tạo thêm tham số Standard loại **SecureString** tên `/basic-chaos/event-tickets/secret-key`, dùng khóa mặc định `alias/aws/ssm`. Tạo giá trị ngẫu nhiên bằng `python -c "import secrets; print(secrets.token_urlsafe(48))"` và nhập trực tiếp trong Console. Mọi EC2 phải đọc cùng một giá trị để phiên đăng nhập hoạt động qua hai AZ và sau khi ASG thay máy. Đổi giá trị sẽ làm hết hiệu lực các cookie phiên hiện có.
5. Nếu Learner Lab không có tên miền riêng và chứng chỉ ACM, có thể chạy demo qua listener HTTP với `TICKETS_COOKIE_SECURE=0`. HTTP truyền mật khẩu, cookie phiên và dữ liệu form ở dạng không mã hóa. Chỉ dùng mật khẩu riêng cho bản demo, thông tin giả và thẻ Sandbox. Giới hạn ingress của SG ALB ở `TesterCidr` là IPv4 công cộng `/32` của máy thử. Cập nhật CIDR khi đổi mạng.

## 2. Đóng gói và tải mã lên S3

Đóng gói mã nguồn phiên bản `v1.1.1` từ thư mục `tuan-02` bằng PowerShell:

```powershell
tar -czf web-week3.tar.gz -C web app.py admin.py booking.py operations.py seatmap.py sessions.py schema.sql migration_v3.sql requirements.txt templates static
tar -tf web-week3.tar.gz
```

Tạo hoặc dùng bucket cùng tài khoản và Region, giữ **Block Public Access**, gắn tag và upload `web-week3.tar.gz` vào key mới `event-tickets/v1.1.1/web.tar.gz`. Giữ nguyên đối tượng của các release trước, kể cả `v1.0.0` và `v1.1.0` nếu có. `LabInstanceProfile` cần quyền đọc đối tượng S3 và đọc, giải mã cả hai tham số SSM bằng quyền AWS của lab. Giữ đối tượng và tham số trong suốt phiên thử để EC2 thay thế có thể tự boot. Cập nhật Launch Template bằng key của release mới và chọn số phiên bản cụ thể.

## 3. Tạo Target Group, ALB và Auto Scaling Group

| Thành phần | Cấu hình |
| --- | --- |
| Target group | Target type **Instances**, VPC tuần 1, HTTP `8080`, health check HTTP `/health`, success code `200`. Có thể bắt đầu với interval 15 giây, timeout 5 giây, healthy và unhealthy threshold đều 2. |
| ALB | **Internet-facing**, IPv4, chọn cả hai subnet Public, dùng SG ALB. Demo Learner Lab dùng listener HTTP `80` theo giới hạn ở mục 1. Triển khai có tên miền riêng dùng HTTPS theo hướng dẫn bên dưới. |
| Launch Template | Amazon Linux 2023 **x86_64**, bản chuẩn, `t3.micro` hoặc cỡ micro được lab cho phép. Root EBS `8 GiB gp3`, **Delete on termination**. Chọn SG ứng dụng, yêu cầu IMDSv2, dùng `LabInstanceProfile` trong **Advanced details**, để ASG chọn subnet. Không cần key pair vì quản trị qua SSM. |
| ASG | Dùng phiên bản Launch Template đã sửa, chọn hai subnet Public và gắn target group. Đặt min/desired/max `2/2/3`. Bật **Elastic Load Balancing health checks**. Bắt đầu với grace period 300 giây và đối chiếu thời gian bootstrap thực tế trước khi đo. |

1. Tạo target group trước và bỏ qua đăng ký instance thủ công. Tạo ALB và listener, sau đó tạo Launch Template.
2. Trong **User data**, dán [user-data.sh](user-data.sh) sau khi thay `APP_ARTIFACT`, `DB_HOST` và các giá trị khác nếu bạn đã đặt khác ở bước 1. Dán nội dung dạng văn bản, không đánh dấu đã mã hóa base64. Launch Template gắn tag cho instance và volume. Tại ASG, đặt tag lan truyền đến instance và cấu hình group metrics nếu dùng dashboard tuần 3.
3. Tạo ASG. Đợi hai instance vào `InService`, mỗi AZ có một target khỏe. Script cài Gunicorn, dùng chứng chỉ CA của RDS để kiểm tra TLS, rồi lưu mật khẩu và khóa phiên vào `/etc/event-tickets/db-password` và `/etc/event-tickets/secret-key` với quyền `0640 root:eventtickets`. Thiếu tham số hoặc thiếu quyền SSM sẽ làm bootstrap dừng trước khi khởi chạy dịch vụ. Dùng SSM để quản trị.

### HTTPS cho production hoặc triển khai có tên miền riêng

1. Trỏ tên miền ứng dụng tới ALB và dùng chứng chỉ ACM khớp tên miền trong cùng Region với ALB. Mở cổng `443` trên SG ALB cho phạm vi client được phép. Tạo listener **HTTPS 443** dùng chứng chỉ ACM và chuyển tới target group trên cổng `8080`. Giữ cổng `8080` của EC2 giới hạn ở nguồn là SG ALB. [AWS về listener HTTPS](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/create-https-listener.html)
2. Đặt listener **HTTP 80** chỉ làm redirect tới **HTTPS 443**. Dùng URL `https://` để mở form, gọi API và thu minh chứng. [AWS về chuyển hướng HTTP sang HTTPS](https://repost.aws/knowledge-center/elb-redirect-http-to-https-using-alb)
3. Trong user data, đặt `TICKETS_COOKIE_SECURE='1'` trước khi tạo phiên bản Launch Template và thay các instance. Flask gắn cờ `Secure` trực tiếp từ cấu hình, độc lập với giao thức giữa ALB và Gunicorn. Kiểm tra `Set-Cookie` của `GET /login` qua HTTPS có `Secure`, `HttpOnly` và `SameSite=Lax`. Kiểm tra URL HTTP chuyển hướng sang cùng tên miền trên HTTPS.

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

### Chuyển phiên bản từ tuần 2 sang tuần 3

1. Lưu phiên bản Launch Template hiện tại và chụp snapshot RDS. Dùng một cửa sổ bảo trì để thay toàn bộ target. Trong listener đang phục vụ app, đặt rule `/health` chuyển tới target group để ALB tiếp tục health check, rồi chuyển mọi rule phục vụ app sang **fixed response 503**. Đợi các request cũ hoàn tất và các lượt giữ 5 phút hết hạn. [AWS về health check của target group](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)
2. Chạy Instance Refresh bằng phiên bản Launch Template trỏ tới key release mới. Khi có EC2 chạy bản mới, chạy `init-db` một lần từ EC2 đó bằng lệnh ở trên. DB dùng chung vẫn giữ mã tra cứu của vé cũ. Người dùng đang đăng nhập cần đăng nhập lại sau lần nâng cấp bổ sung `session_version`. Đăng xuất thu hồi các phiên của tài khoản trên mọi EC2.
3. Giữ chế độ bảo trì cho đến khi Instance Refresh báo **Successful**, toàn bộ target cũ đã deregister, cả hai AZ có target khỏe và `curl -fsS http://127.0.0.1:8080/health` qua SSM trên **từng** target trả `"version":"1.1.1"`. Kiểm tra `/db` trên từng target trả `200`. Chỉ sau đó mới mở lại forwarding cho app. **Không phục vụ đồng thời tuần 2 và tuần 3 qua cùng listener**, kể cả qua rule có trọng số. Mở lại trang đặt vé sau cửa sổ bảo trì.
4. Kiểm tra một mã vé cũ và đặt một đơn mới khi đã đăng nhập. Đơn mới phải xuất hiện trong **Vé của tôi**. Nếu cần rollback, bật lại chế độ bảo trì trước khi thay toàn bộ target và giữ DB hiện tại để bảo toàn các đơn đã ghi.

## 5. Kiểm tra và lưu minh chứng

```powershell
$vegoUrl = 'http://<DNS-cua-ALB>' # Demo Learner Lab. Với HTTPS, dùng https://<ten-mien>.
curl.exe -i "$vegoUrl/health"
curl.exe -i "$vegoUrl/db"
```

- Trước khi khởi tạo dữ liệu, `/health` có thể trả 200 trong khi `/db` trả 503. Sau khi khởi tạo, kiểm tra cả hai trả 200. Dùng header `X-App-Instance` để xác định máy phục vụ request.
- Mở DNS của ALB, tạo tài khoản rồi đặt vé. Thử **Thẻ bị từ chối (4000…)** rồi chọn **Thẻ duyệt (4242…)** trong cùng lượt giữ. Thử thêm một đơn bằng **Chuyển khoản QR (Sandbox)** và kiểm tra cả hai trong **Vé của tôi** sau khi đăng xuất rồi đăng nhập. Đặt vé miễn phí với tư cách khách và kiểm tra **Tra cứu vé**. Dùng cùng một vị trí ghế ở hai suất, soát QR tại cổng nội bộ và xuất CSV đúng suất.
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

### Tuần 3 · Kịch bản 05 · Truy vấn chậm có thời hạn

Qua SSM Run Command với quyền root, chạy trên một EC2 đã có dữ liệu. File điều khiển nằm trên từng EC2 trong thư mục `/etc/event-tickets` có quyền `0750 root:eventtickets`. Chọn cả hai máy nếu muốn mọi request qua ALB cùng gặp lỗi trong thời gian thử.

```bash
control=$(mktemp /etc/event-tickets/.slow-db.XXXXXX)
printf '{"sleep_seconds":2,"expires_at":%s}\n' "$(( $(date +%s) + 45 ))" > "$control"
chown root:eventtickets "$control"
chmod 0640 "$control"
mv -f -- "$control" /etc/event-tickets/slow-db.json
curl -i http://127.0.0.1:8080/db
curl -i http://127.0.0.1:8080/health
journalctl -u event-tickets --since '2 minutes ago' --no-pager | grep 'slow_query_injected=true'
```

`/db` trả `503` sau khoảng 1,5 giây do `statement_timeout`, với SQLSTATE `57014` trong log. `/health` vẫn trả `200`. Sau 45 giây, gọi lại `/db` để xác nhận `200`, rồi xóa `/etc/event-tickets/slow-db.json`. TTL dùng Unix timestamp theo giây và tối đa 3600 giây kể từ lúc đọc. Giới hạn file là 1024 byte. Nếu đặt `SLOW_DB_CONTROL_FILE` trong môi trường dịch vụ để đổi đường dẫn, giữ thư mục chỉ cho root ghi. Dùng `X-App-Instance` để đối chiếu kết quả nếu đo qua ALB.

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
$env:TICKETS_SECRET_KEY = & .\.venv\Scripts\python.exe -c 'import secrets; print(secrets.token_urlsafe(48))'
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

Giữ `TICKETS_ADMIN_PASSWORD` và `TICKETS_CHECKIN_PASSWORD` chỉ trong cấu hình dịch vụ nội bộ. Trên một EC2, tạo file `/etc/event-tickets/admin.env` qua SSM với `SECRET_KEY_FILE=` để dùng khóa riêng, `TICKETS_COOKIE_SECURE=0` cho HTTP trên loopback qua đường hầm SSM, cùng `TICKETS_SECRET_KEY`, `TICKETS_ADMIN_PASSWORD` và `TICKETS_CHECKIN_PASSWORD` với giá trị riêng cho từng biến. Đặt quyền `0640`, chủ sở hữu `root:eventtickets`. Chạy dịch vụ nội bộ chỉ lắng nghe loopback:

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

Từ `tuan-02/web`, trỏ biến PostgreSQL vào DB dùng thử và chạy `.\.venv\Scripts\python.exe -m unittest -v test_booking`. Bộ tích hợp dùng schema riêng và dọn schema sau khi chạy. Khi máy chủ PostgreSQL không liên lạc được, unittest bỏ qua nhóm tích hợp và vẫn chạy nhóm unit. PostgreSQL khóa dòng suất trong các giao dịch ghi tồn kho hoặc soát vé. API trả `409` khi ghế hoặc số lượng đã đổi, `402` khi Sandbox từ chối thẻ và `503` khi kết nối DB bị gián đoạn. Trình duyệt tự thử lại hai lần sau 1,5 và 3 giây với cùng mã yêu cầu nếu gặp lỗi mạng hoặc HTTP `502`, `503`, `504`. Lượt giữ tự hết hạn sau 5 phút hoặc khi suất bắt đầu, tùy thời điểm nào đến trước.

Luồng hạng vé và câu hỏi tham khảo [Ticketbox](https://static.ticketbox.vn/static-page/landingpages/vba-quychehoatdong-v2/docs/quy-che-hoat-dong.pdf#page=12). Sơ đồ tương tác tham khảo [Ticketmaster](https://help.ticketmaster.com/hc/en-us/articles/9786899270545-What-is-the-interactive-seat-map-and-how-do-I-use-it) và [Eventbrite](https://www.eventbrite.com/features/reserved-seating/). Cơ chế giữ chỗ có thời hạn tham khảo [Seats.io](https://docs.seats.io/docs/api/hold-tokens/).

Tham khảo [AWS về EC2 user data](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/user-data.html), [AWS về ELB health checks cho ASG](https://docs.aws.amazon.com/autoscaling/ec2/userguide/attach-load-balancer-asg.html) và [AWS về TLS với RDS PostgreSQL](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Concepts.General.SSL.html).
