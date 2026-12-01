from PIL import Image, ImageDraw
import os

# Ensure directories exist
os.makedirs("examples/oggy", exist_ok=True)
os.makedirs("examples/jerry", exist_ok=True)
os.makedirs("examples/tom", exist_ok=True)
os.makedirs("examples/augie", exist_ok=True)

def create_img(path, w, h, color):
    img = Image.new("RGBA", (w, h), color)
    img.save(path)
    print(f"Created {path}")

def big_label(img, xy, text, scale=3):
    small = Image.new("RGBA", (len(text) * 6 + 4, 14), (0, 0, 0, 170))
    ImageDraw.Draw(small).text((2, 1), text, fill=(255, 255, 255, 255))
    big = small.resize((small.width * scale, small.height * scale), Image.NEAREST)
    img.paste(big, xy, big)

def create_grid_bg(path, w, h):
    img = Image.new("RGBA", (w, h), (30, 60, 140, 255))
    d = ImageDraw.Draw(img)
    for x in range(0, w + 1, 120):
        color = (210, 210, 255, 255) if x % 360 == 0 else (70, 100, 180, 255)
        d.line([(x, 0), (x, h)], fill=color, width=1)
    for y in range(0, h + 1, 120):
        color = (210, 210, 255, 255) if y % 360 == 0 else (70, 100, 180, 255)
        d.line([(0, y), (w, y)], fill=color, width=1)
    for x in range(0, w, 360):
        for y in range(0, h, 360):
            big_label(img, (x + 6, y + 6), f"{x},{y}")
    cx, cy = w // 2, h // 2
    d.line([(cx - 50, cy), (cx + 50, cy)], fill=(255, 0, 0, 255), width=4)
    d.line([(cx, cy - 50), (cx, cy + 50)], fill=(255, 0, 0, 255), width=4)
    img.save(path)
    print(f"Created {path}")

# Backgrounds
create_img("examples/bg.png", 400, 400, (0, 0, 255, 255))
create_grid_bg("examples/bg_wide.png", 2160, 1280)

# ==========================
# 1. OGGY (Red/Yellow Theme)
# ==========================
create_img("examples/oggy/body.png", 40, 60, (255, 0, 0, 255))
create_img("examples/oggy/part_9.png", 30, 30, (255, 255, 0, 255))
create_img("examples/oggy/part_10.png", 15, 15, (0, 255, 0, 255))
create_img("examples/oggy/part_6.png", 10, 30, (0, 128, 0, 255))
create_img("examples/oggy/part_8.png", 15, 15, (255, 0, 255, 255))
create_img("examples/oggy/part_5.png", 10, 30, (128, 0, 128, 255))
create_img("examples/oggy/part_3.png", 12, 40, (165, 42, 42, 255))
create_img("examples/oggy/part_4.png", 12, 40, (0, 0, 0, 255))

create_img("examples/oggy/face_eyes_happy.png", 10, 5, (0, 0, 0, 255))
create_img("examples/oggy/face_eyes_sad.png", 10, 5, (0, 0, 255, 255))
create_img("examples/oggy/face_mouth_open.png", 8, 8, (255, 100, 100, 255))
create_img("examples/oggy/face_mouth_closed.png", 8, 4, (100, 0, 0, 255))

# ==========================
# 2. JERRY (Green/Cyan Theme)
# ==========================
create_img("examples/jerry/body.png", 30, 40, (0, 255, 0, 255))
create_img("examples/jerry/part_9.png", 20, 20, (0, 255, 255, 255))
create_img("examples/jerry/part_10.png", 10, 10, (0, 128, 0, 255))
create_img("examples/jerry/part_6.png", 8, 20, (0, 64, 0, 255))
create_img("examples/jerry/part_8.png", 10, 10, (0, 128, 0, 255))
create_img("examples/jerry/part_5.png", 8, 20, (0, 64, 0, 255))
create_img("examples/jerry/part_3.png", 10, 20, (0, 0, 0, 255))
create_img("examples/jerry/part_4.png", 10, 20, (0, 0, 0, 255))

create_img("examples/jerry/face_eyes_happy.png", 8, 4, (0, 0, 0, 255))
create_img("examples/jerry/face_mouth_open.png", 6, 6, (255, 100, 100, 255))

# ==========================
# 3. TOM (Gray/White Theme)
# ==========================
create_img("examples/tom/body.png", 35, 50, (128, 128, 128, 255))
create_img("examples/tom/part_9.png", 25, 25, (200, 200, 200, 255))
create_img("examples/tom/part_10.png", 12, 12, (50, 50, 50, 255))
create_img("examples/tom/part_6.png", 9, 25, (30, 30, 30, 255))
create_img("examples/tom/part_8.png", 12, 12, (50, 50, 50, 255))
create_img("examples/tom/part_5.png", 9, 25, (30, 30, 30, 255))
create_img("examples/tom/part_3.png", 11, 30, (20, 20, 20, 255))
create_img("examples/tom/part_4.png", 11, 30, (20, 20, 20, 255))

create_img("examples/tom/face_eyes_happy.png", 9, 5, (0, 0, 0, 255))
create_img("examples/tom/face_mouth_open.png", 7, 7, (255, 100, 100, 255))

# ==========================
# 4. AUGIE (Blue/Sky Theme)
# ==========================
create_img("examples/augie/body.png", 38, 56, (96, 165, 250, 255))
create_img("examples/augie/part_9.png", 32, 32, (219, 234, 254, 255))
create_img("examples/augie/part_10.png", 14, 17, (37, 99, 235, 255))
create_img("examples/augie/part_6.png", 10, 25, (29, 78, 216, 255))
create_img("examples/augie/part_8.png", 14, 17, (37, 99, 235, 255))
create_img("examples/augie/part_5.png", 10, 25, (29, 78, 216, 255))
create_img("examples/augie/part_3.png", 11, 28, (30, 64, 175, 255))
create_img("examples/augie/part_4.png", 11, 28, (30, 64, 175, 255))

create_img("examples/augie/face_eyes_happy.png", 10, 5, (15, 23, 42, 255))
create_img("examples/augie/face_eyes_sad.png", 10, 5, (37, 99, 235, 255))
create_img("examples/augie/face_mouth_open.png", 8, 8, (239, 68, 68, 255))
create_img("examples/augie/face_mouth_closed.png", 8, 4, (153, 27, 27, 255))

print("All assets generated successfully!")
        
