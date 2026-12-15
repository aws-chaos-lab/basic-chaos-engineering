import io

from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError


def normalize_image(raw):
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG"]) as source:
            if source.width * source.height > 4_000_000 or min(source.size) < 80:
                raise ValueError("Ảnh phải từ 80 px mỗi chiều và tối đa 4 triệu pixel.")
            oriented = ImageOps.exif_transpose(source).convert("RGBA")
            background = Image.new("RGBA", oriented.size, "white")
            background.alpha_composite(oriented)
            output = io.BytesIO()
            background.convert("RGB").save(output, format="PNG")
            return output.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        raise ValueError("Ảnh PNG hoặc JPEG không đọc được.") from error


def propose_seats(png, region, min_size, max_size):
    import cv2
    import numpy as np

    image = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    height, width = image.shape
    left, top, right, bottom = region
    x0, y0, x1, y1 = round(left * width), round(top * height), round(right * width), round(bottom * height)
    crop = image[y0:y1, x0:x1]
    if min(crop.shape) < min_size:
        raise ValueError("Vùng quét quá nhỏ.")
    _, mask = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    count, _, stats, centers = cv2.connectedComponentsWithStats(mask, connectivity=8)
    points = []
    for index in range(1, count):
        x, y, w, h, area = stats[index]
        if not (min_size <= w <= max_size and min_size <= h <= max_size):
            continue
        if x == 0 or y == 0 or x + w == crop.shape[1] or y + h == crop.shape[0]:
            continue
        if 0.65 <= w / h <= 1.55 and area / (w * h) >= 0.32:
            cx, cy = centers[index]
            points.append((float(cx + x0), float(cy + y0), int(h)))
    if len(points) > 500:
        raise ValueError("Vùng quét có hơn 500 điểm. Hãy thu hẹp vùng hoặc chỉnh kích thước ghế.")
    if not points:
        return []
    tolerance = float(np.median([point[2] for point in points])) * 0.6
    rows = []
    for point in sorted(points, key=lambda item: (item[1], item[0])):
        if not rows or point[1] - rows[-1][0][1] > tolerance:
            rows.append([])
        rows[-1].append(point)
    return [
        {"x": round(x / width, 6), "y": round(y / height, 6), "row": str(row_number), "number": str(number)}
        for row_number, row in enumerate(rows, 1)
        for number, (x, y, _) in enumerate(sorted(row), 1)
    ]


def sample_map():
    image = Image.new("RGB", (840, 470), "#f2effa")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((145, 24, 695, 85), radius=20, fill="#ded8ec")
    draw.text((420, 54), "SAN KHAU", fill="#443658", anchor="mm")
    for start in (145, 465):
        for y in range(150, 413, 52):
            for x in range(start, start + 241, 48):
                draw.ellipse((x - 11, y - 11, x + 11, y + 11), fill="#402e64")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def sample_seats(png):
    seats = []
    for section, tier, region in (
        ("Trái", "vip", [0.12, 0.25, 0.49, 0.94]),
        ("Phải", "standard", [0.51, 0.25, 0.90, 0.94]),
    ):
        for point in propose_seats(png, region, 12, 32):
            seats.append(dict(point, section=section, tier=tier, id=f"s{len(seats) + 1}"))
    return seats
