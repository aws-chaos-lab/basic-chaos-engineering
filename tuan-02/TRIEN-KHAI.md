# Végo trên AWS Learner Lab

[Ứng dụng Flask](web/app.py) · [Schema PostgreSQL](web/schema.sql) · [Script EC2 user data](user-data.sh) · [Hạ tầng tuần 1](../tuan-01/tai-lieu/TRIEN-KHAI.md)

## 1. Chuẩn bị mạng, RDS và mật khẩu

1. Mở phiên Learner Lab, dùng `us-east-1` và triển khai lại stack mạng nếu đã dọn từ tuần 1. Lấy Outputs của stack hiện tại. Giữ `Project=basic-chaos-engineering` và `Owner=<mã nhóm hoặc MSSV>` trên các tài nguyên hỗ trợ tag.
2. Mở **RDS → Databases → Create database → Standard create → PostgreSQL**. Chọn **Multi-AZ DB instance** có một standby và dùng lớp DB được lab cho phép. Cấu hình VPC tuần 1, DB subnet group và **chỉ** gắn SG DB. Chọn **Public access: No**. Đặt **Initial database name** là `eventtickets`, user ví dụ `ticketadmin`, chọn quản lý mật khẩu thủ công. Chờ trạng thái `Available` rồi lưu **Endpoint** kết nối, cổng `5432`.
3. Trong **Systems Manager → Parameter Store**, tạo tham số Standard loại **SecureString**, tên `/basic-chaos/event-tickets/db-password`, dùng khóa mặc định `alias/aws/ssm`. Nhập mật khẩu PostgreSQL từ bước trên trực tiếp trong Console. Script lấy mật khẩu bằng quyền của EC2. Hướng dẫn dùng tài khoản quản trị DB cho cả khởi tạo và demo trong lab. Tài khoản này có quyền rộng trong PostgreSQL.
4. Dùng dữ liệu giả khi thử form. ALB mở HTTP cho IP công cộng `/32` của máy thử như cấu hình tuần 1. Nếu dùng mạng khác khi quay demo, cập nhật `TesterCidr` của stack.

## 2. Đóng gói và tải mã lên S3

Dùng [gói web.tar.gz](web.tar.gz) có sẵn. Nếu đã sửa mã nguồn, đóng gói lại từ thư mục `tuan-02` bằng PowerShell:

```powershell
tar -czf web.tar.gz -C web app.py admin.py booking.py seatmap.py schema.sql requirements.txt templates static
tar -tf web.tar.gz
```

Tạo hoặc dùng bucket cùng tài khoản và Region, giữ **Block Public Access**, gắn tag và upload `web.tar.gz` vào key `event-tickets/v2/web.tar.gz`. Bucket phải cho phép `LabInstanceProfile` đọc đối tượng qua quyền AWS có sẵn. Giữ đối tượng và tham số trong suốt phiên thử để EC2 thay thế có thể tự boot. Khi triển khai bản mới, dùng key mới và cập nhật phiên bản Launch Template.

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

Lệnh tạo hoặc nâng cấp bảng và khởi tạo sáu sự kiện mẫu. Chạy lại tuần tự nếu cần. Schema và seed có thể áp dụng lại, vé cũ vẫn tra cứu được. Khi nâng cấp app cũ, chạy `init-db` từ gói mới trước khi mở lưu lượng đặt vé cho bản mới. App trên cả hai EC2 dùng chung RDS. EC2 thay thế chỉ cần cài app và kết nối vào DB đã khởi tạo.

## 5. Kiểm tra và lưu minh chứng

```powershell
$week2Alb = 'http://<DNS-cua-ALB>'
curl.exe -i "$week2Alb/health"
curl.exe -i "$week2Alb/db"
```

- Trước khi khởi tạo dữ liệu, `/health` có thể trả 200 trong khi `/db` trả 503. Sau khi khởi tạo, kiểm tra cả hai trả 200. Dùng header `X-App-Instance` để xác định máy phục vụ request.
- Mở DNS của ALB trong trình duyệt. Dùng tên và email giả để đặt một vé **Saigon Courtside** theo số lượng và một ghế **Đêm nhạc Tần Số**. Dùng **Tra cứu vé** để mở lại mã đã nhận. Gửi lại cùng yêu cầu xác nhận qua kiểm thử tích hợp để kiểm tra mã vé giữ nguyên.
- Chụp Target Group với hai target `healthy` ở hai AZ, ASG `2 InService`, RDS Multi-AZ `Available`, SSM Run Command thành công và trang xác nhận vé qua DNS ALB. Ghi Region, Account ID và thời điểm theo yêu cầu môn học.
- Nếu EC2 chưa khỏe, qua SSM kiểm tra `sudo tail -n 80 /var/log/cloud-init-output.log`, `sudo systemctl status event-tickets` và `sudo journalctl -u event-tickets -n 80 --no-pager`. Nếu log báo `AccessDenied` ở S3 hoặc Parameter Store, kiểm tra chính xác bucket/key, tên tham số, Region và quyền đọc của profile Learner Lab. Nếu lab chặn quyền cần thiết, lưu lỗi và trao đổi với GVHD để lấy cách cấp cấu hình được lab hỗ trợ.
- Nếu web trả 503 ở lần chạy đầu, kiểm tra lệnh `init-db`, endpoint RDS và SG `APP → DB:5432`. Lỗi 503 trong lúc DB bị gián đoạn là số liệu đưa vào thử nghiệm tuần 3.
- Trong [worklog](../WORKLOG.md), ghi phần AI đã hỗ trợ viết mã, script và tài liệu, cùng các cấu hình và luồng mà nhóm đã tự chạy để kiểm tra.

Cuối phiên lưu minh chứng và Git commit, sau đó dọn ASG trước để EC2 không tự sinh lại. Kiểm tra EC2/EBS, xóa listener/ALB và target group, xử lý RDS và snapshot theo nhu cầu lưu dữ liệu thử, dọn Launch Template, tham số và artifact của nhóm khi không còn sử dụng. Ghi tài nguyên giữ lại và chi phí. Xóa stack mạng sau khi đã gỡ các thành phần dùng VPC.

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
.\.venv\Scripts\python.exe -m flask --app app run --host 127.0.0.1 --port 8081
```

1. Vào [trang quản trị local](http://127.0.0.1:8081/admin/). Tạo sự kiện, nhập thông tin, đặt hạng vé và thêm câu hỏi tùy hoạt động. Câu hỏi nhiều lựa chọn dùng một phương án mỗi dòng.
2. Chọn **Chọn ghế**, tải [ảnh sơ đồ mẫu](web/static/sample-seatmap.png) lên và thiết lập mã khu, hạng vé. Kéo vùng quét riêng cho cụm trái và cụm phải, mỗi cụm có 36 ký hiệu ghế. Thông số mẫu là 12–32 px.
3. Bấm **Nhận diện ghế**. Sửa điểm, khu, hàng hoặc số ghế trong **Chỉnh sửa ghế**. Dùng **Đặt ghế thủ công** để thêm điểm thiếu hoặc **Di chuyển ghế** để kéo ghế về đúng tâm. Đánh dấu đã duyệt và bấm **Mở nhận đặt vé**. Kiểm tra bản công khai tại cổng 8080.
4. Dùng ảnh PNG/JPEG tối đa 5 MB và 4 triệu pixel. Thuật toán phù hợp nhất với ký hiệu ghế tách rời, tối trên nền sáng và xếp theo hàng ngang. Sơ đồ có ký hiệu dính nhau, nghiêng hoặc nhiều chữ cần hiệu chỉnh thủ công. Hệ thống lấy khu và hạng vé từ cấu hình quản trị.

### Quản trị trong lab qua SSM

Giữ dịch vụ web ALB ở cổng 8080 với cấu hình mặc định. Trên một EC2, tạo file `/etc/event-tickets/admin.env` cho `TICKETS_SECRET_KEY` và `TICKETS_ADMIN_PASSWORD` từ phiên SSM tương tác, đặt quyền `0640`, chủ sở hữu `root:eventtickets`. Dùng chuỗi ngẫu nhiên riêng cho hai giá trị. Chạy một dịch vụ nội bộ chỉ lắng nghe loopback:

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

Từ `tuan-02/web`, trỏ biến PostgreSQL vào DB dùng thử và chạy `.\.venv\Scripts\python.exe -m unittest -v test_booking`. Bộ kiểm thử dùng schema riêng và dọn schema sau khi chạy. PostgreSQL khóa bản ghi sự kiện trong giao dịch khi giữ hoặc xác nhận, nên cả hai EC2 cùng kiểm tra một tồn kho. API trả `409` khi ghế hoặc số lượng đã đổi, và `503` khi kết nối cơ sở dữ liệu bị gián đoạn. Lượt giữ tự hết hạn sau 5 phút.

Luồng hạng vé và câu hỏi tham khảo [Ticketbox](https://static.ticketbox.vn/static-page/landingpages/vba-quychehoatdong-v2/docs/quy-che-hoat-dong.pdf#page=12). Sơ đồ tương tác tham khảo [Ticketmaster](https://help.ticketmaster.com/hc/en-us/articles/9786899270545-What-is-the-interactive-seat-map-and-how-do-I-use-it) và [Eventbrite](https://www.eventbrite.com/features/reserved-seating/). Cơ chế giữ chỗ có thời hạn tham khảo [Seats.io](https://docs.seats.io/docs/api/hold-tokens/).

Tham khảo [AWS về EC2 user data](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/user-data.html), [AWS về ELB health checks cho ASG](https://docs.aws.amazon.com/autoscaling/ec2/userguide/attach-load-balancer-asg.html) và [AWS về TLS với RDS PostgreSQL](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Concepts.General.SSL.html).
