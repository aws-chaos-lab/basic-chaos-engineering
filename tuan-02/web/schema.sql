CREATE TABLE IF NOT EXISTS events (
    id integer PRIMARY KEY,
    name text NOT NULL,
    event_date date NOT NULL,
    event_time time NOT NULL,
    venue text NOT NULL,
    description text NOT NULL
);

CREATE TABLE IF NOT EXISTS registrations (
    request_id uuid PRIMARY KEY,
    code varchar(20) NOT NULL UNIQUE,
    event_id integer NOT NULL REFERENCES events(id),
    attendee_name varchar(100) NOT NULL,
    email varchar(254) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO events (id, name, event_date, event_time, venue, description)
VALUES
    (1, 'Cloud Lab Day', '2027-01-16', '09:00', 'Phòng A202',
     'Cùng xây dựng một ứng dụng có khả năng phục hồi trên AWS và quan sát hệ thống khi có sự cố.'),
    (2, 'Chuyện nghề DevOps', '2027-01-23', '14:00', 'Hội trường B',
     'Gặp gỡ các bạn cùng ngành và trao đổi kinh nghiệm triển khai, giám sát ứng dụng.'),
    (3, 'PostgreSQL thực hành', '2027-01-30', '09:30', 'Phòng C103',
     'Thực hành thiết kế dữ liệu, đọc truy vấn và kiểm tra cách ứng dụng xử lý khi kết nối bị gián đoạn.')
ON CONFLICT (id) DO NOTHING;

ALTER TABLE events ADD COLUMN IF NOT EXISTS category text NOT NULL DEFAULT 'Workshop';
ALTER TABLE events ADD COLUMN IF NOT EXISTS booking_mode text NOT NULL DEFAULT 'quantity'
    CHECK (booking_mode IN ('quantity', 'seating'));
ALTER TABLE events ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'published'
    CHECK (status IN ('draft', 'published', 'closed'));
ALTER TABLE events ADD COLUMN IF NOT EXISTS settings jsonb NOT NULL DEFAULT '{}';
ALTER TABLE events ADD COLUMN IF NOT EXISTS map_png bytea;
ALTER TABLE events ADD COLUMN IF NOT EXISTS cover text;
ALTER TABLE events ADD COLUMN IF NOT EXISTS draft_version integer NOT NULL DEFAULT 0;
CREATE SEQUENCE IF NOT EXISTS custom_event_ids START WITH 100;

ALTER TABLE registrations ADD COLUMN IF NOT EXISTS items jsonb NOT NULL DEFAULT '[]';
ALTER TABLE registrations ADD COLUMN IF NOT EXISTS answers jsonb NOT NULL DEFAULT '{}';
ALTER TABLE registrations ADD COLUMN IF NOT EXISTS total bigint NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS booking_holds (
    token uuid PRIMARY KEY,
    event_id integer NOT NULL REFERENCES events(id),
    selection jsonb NOT NULL,
    items jsonb NOT NULL,
    total bigint NOT NULL CHECK (total >= 0),
    expires_at timestamptz NOT NULL,
    confirmed boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS booking_holds_event_expiry ON booking_holds (event_id, expires_at);
