# CineBox System Guide

Ye file batati hai: system kaise kaam karta hai, API/keys kaise jodein, aur kamzor jagah (loose points) kaun si hain.
(Dec 2026. Cairo + FFmpeg + Telegram, Render par Docker server.)
Update 18 Dec 2026: Pango text rendering add hui (Hindi/Odia shaping).

---

## 1. System ek nazar me


Client (curl / Hoppscotch / koi bot)
|  POST /render  (JSON body, key ke saath)
v
app.py        -> key check, galat key par rok, key body se hatana, ek baar me ek render
checking.py   -> mode (image/video), fps (default 15), 3 se zyada frames = video,
JSON mode ya Code mode tay karna, route chunna
pipeline.py   -> route ke hisaab se kaam chalana, errors Telegram par bhejna
|
+-- JSON mode : renderer.py + shapes.py (+ text.py)  -> Cairo se frames
+-- Code mode : code_runner.py -> alag process me tumhara Python draw()
|
+-- image : PNG (max 3)  -> Telegram
+-- video : frames -> ffmpeg_writer.py (FFmpeg) -> mp4 -> Telegram
telegram_sender.py -> photo / video / error message (retry, token log me nahi)

Routes: `raw_image`, `raw_video` (JSON mode), `code_image`, `code_video` (Code mode).

## 2. Files aur unka kaam

| File | Kaam |
|---|---|
| `app.py` | HTTP server, key/auth, lock, error response |
| `checking.py` | mode, fps, frames ke rules, route |
| `pipeline.py` | poora flow, errors Telegram par |
| `renderer.py` | JSON ki layers frame par draw karna |
| `shapes.py` | shape ke naam (circle, ellipse, path...) ko Cairo commands me badalna |
| `text.py` | text ki lines (Pango se, Hindi/Odia shaping) |
| `code_runner.py` | user ka Python code alag process me chalana |
| `ffmpeg_writer.py` | frames se mp4 (even width/height zaruri) |
| `telegram_sender.py` | Telegram par bhejna |
| `Dockerfile`, `requirements.txt` | server ka environment (Cairo, Pango, Noto fonts, FFmpeg, pycairo, PyGObject, Flask) |

## 3. Request ke do tareeke

**JSON mode** (shapes se):


{
"key": "TUMHARI-KEY",
"meta": {"mode": "image", "canvas": {"width": 720, "height": 1280}},
"world": {"palette": {"background": "#05070d"}},
"frames": [ {"layers": [
{"shape": "circle", "x": 0.5, "y": 0.5, "size": 0.2,
"fill": {"type": "solid", "color": "#ff0000"}}
]} ]
}

- `x`, `y` 0 se 1 ke beech (0.5 = beech). Circle ka radius = `size` x canvas ki chhoti side.
- Ellipse ka size: chaudai = `size` x width, lambai = `size` x height. Rotation `rotation` me, degrees me.
- JSON me loop nahi hota. Zyada layers ho to script se JSON banao.

**Code mode** (Python se):


{
"key": "TUMHARI-KEY",
"meta": {"mode": "video", "fps": 15, "frames": 90,
"canvas": {"width": 720, "height": 1280}},
"code": "def draw(ctx, frame, total, W, H):\n    ctx.arc(W/2, H/2, 100 + frame, 0, 6.283)\n    ctx.fill()"
}

- `draw` har frame par chalta hai: `frame` 0 se `total-1`.
- Background kaala, source rang safed milta hai. `cairo`, `math`, `random` pehle se import hain.
- Code mode me `meta.frames` ek **number** hai. `code` aur `frames` (list) dono ek saath nahi.

**Common rules:**
- mode: `image` ya `video` (na likha ho to `video`). Image me 3 se zyada frames hon to apne aap video.
- fps: sirf 15, 20, 25. Na likha ho to 15.
- Video me width aur height **dono even** hone chahiye.
- Image me koi bhi size chalta hai.

## 4. Key / API kaise jodein

**Key kahan jaati hai:** body me `"key"` field, ya header `X-Auth-Token`. Server body se key turant hata deta hai; wo aage kahin nahi jaati (code, logs, Telegram, response).

**Key banao (lambi, random, 32+ akshar).** Termux me:


python -c "import secrets; print(secrets.token_urlsafe(32))"

**Render par lagao:** Dashboard -> apni service -> Environment -> Add Environment Variable.

- Name: `RENDER_KEYS`
- Value (ek JSON list, har insaan/system ki ek entry):


[{"name":"lkj","key":"YAHAN-LAMBI-KEY","allow":["json","code"]},
{"name":"dost","key":"DUSRI-LAMBI-KEY","allow":["json"]}]

- `allow`: `"json"` = sirf shapes wala mode. `"code"` = Python code mode bhi.
- Naya system/insaan jodna = list me ek aur entry. Kisi ko hatana = uski entry hatao. Key leak ho to sirf wahi entry badlo.
- Save karne par Render apne aap redeploy karta hai.
- Purana `RENDER_SECRET` bhi chalta hai (ek key, poori permission).

**Na bhoolna:**
- `TELEGRAM_BOT_TOKEN` aur `TELEGRAM_CHAT_ID` Render environment me honi chahiye.
- `RENDER_KEYS` na ho aur `RENDER_SECRET` bhi na ho: JSON mode khula rehta hai, **code mode band** rehta hai.
- `RENDER_KEYS` galat likhi ho: har POST band (503).
- Key kisi screenshot, group, GitHub ya Hoppscotch ke saved request me mat rakhna.

**Test (curl):**


curl -X POST https://cinebox-lab.onrender.com/render 
-H "Content-Type: application/json" 
-d @t.json

(`t.json` me `"key"` field rakho.)

**Response ke code:** 200 theek, 400 galat request, 401 galat key, 403 is key ko ye mode allowed nahi, 429 busy ya block, 500 render fail, 503 auth config galat.

## 5. Loose points (kamzor jagah)

### A. Suraksha (sabse zaruri)
1. **Code mode me server par Python chalta hai.** Wo container ki files, `/app` ka code aur internet tak pahunch sakta hai.
2. **Khaali environment poori suraksha nahi hai.** Code ko env variables nahi milte, par wo isi user ke roop me chalta hai, to Linux me `/proc` se parent process ka environment padh sakta hai. **Telegram token ko chori se bachane ki guarantee nahi.** Asli bachav: alag worker server jisme koi secret ho hi nahi.
3. **Fork bomb / alag process:** time limit sirf us child process ko maarta hai. Code jo naye process chalaye wo bach sakte hain. Process group kill aur process ki limit jodni chahiye.
4. **Key leak = poora code-run access** us key ke liye. Isliye key lambi, alag-alag, aur code-allow sirf bharose ke logon ko.
5. **Galat key ka counter memory me hai.** Server restart par reset hota hai. IP badal-badalkar koshish rok nahi paata.
6. **Import par koi rok nahi:** code me kuch bhi import ho sakta hai.

### B. Server ki taaqat aur limits
7. **Ek baar me ek hi render.** Doosra request `429 busy` paata hai (queue nahi).
8. **Free Render:** server so jaata hai (pehli request par 30-50 sec), memory kam (container ki limit hamare 1.5 GB limit se kam ho sakti hai, to bhaari code "process stopped unexpectedly" ke saath mar sakta hai), CPU dheema.
9. **Request lambi chalti hai** (sync). Bade video par client ya proxy ka timeout aa sakta hai. Chhote video se shuru karo.
10. **Timeout 240 sec** (gunicorn 300 sec se kam, jaanbujhkar).
11. **Telegram ki seema:** photo ~10 MB, video ~50 MB. Photo compress hoti hai (exact image chahiye to document bhejna padega).
12. **Disk temporary hai:** redeploy par sab saaf. Output sirf Telegram me bachta hai.
13. **Telegram band ho to error bhi nahi pahunchta.** Tab sirf server log me dikhta hai (aur Render ke log bhi lambe samay tak nahi rehte).

### C. Rendering ki kamiyan
14. **JSON mode me galat shape ka naam chupchaap skip hota hai** (jaise `line`). Error nahi aata. Aage badalna chahiye.
15. **`shapes.py` me nahi hai:** line, outline (stroke), curve wali path, nokdaar petal. Abhi hai: rect, rounded_rect, circle, gradient_circle, ellipse, triangle, path (seedhi lines).
16. **Radial gradient sirf beech se** shuru hota hai (roshni ek taraf se aane wala effect nahi).
17. **JSON field ke naam sakht hain:** `size` (rx/ry nahi), `rotation` degrees me (angle/radians nahi), `fill.color` (color nahi). Galat naam ignore hote hain.
18. **Hindi/Odia text:** Pango + Noto fonts (Devanagari, Odia) jud chuke hain (18 Dec 2026). Ab dabbe nahi dikhne chahiye. Naya font chahiye to Dockerfile me jodo aur text.py ki FONT_FAMILY list me naam daalo. `code_runner` ke user code me `ctx.show_text` Pango se alag rahega (sirf plan-line text Pango se aata hai).
19. **numpy** installed nahi hai (realistic noise wale code ke liye `requirements.txt` me jodna padega).
20. **World library aur video effect hold par hain** (abhi kaam nahi).

### D. Code ki banawat
21. `checking.py` aur `pipeline.py` ek-dusre ko import karte hain (circular). Abhi theek chal raha hai, par naya code jodte waqt dhyan rakhna.
22. `app.py` ka `_state` aur lock memory me hain. Gunicorn me **1 worker** hi rakhna (zyada karoge to lock kaam nahi karega).
23. **Do-do jagah rules:** mode/fps ke rules `checking.py` me, canvas ke `pipeline.py` aur `code_runner.py` me. Badalte waqt teeno dekho.

## 6. Pehle kya sudharna chahiye (mera sujhav)

1. Alag worker server, jisme koi secret na ho (sabse bada suraksha sudhar).
2. Child process ka **process group** banakar kill karna + process ki limit.
3. JSON mode me unknown shape par error (Telegram me).
4. `shapes.py`: `line`, `stroke`, curve wali path.
5. numpy, jab zarurat pade. (Hindi/Odia font ho chuka.)
6. Queue ya "busy" ka behtar jawab.

## 7. Test list (ek-ek karke)

1. JSON image, 1 circle (pass hua).
2. JSON image, 2 aur 3 frames (pass hua), 4 frames = video.
3. Video, odd size -> saaf error (pass hua).
4. Code mode: bina key -> 401/403.
5. Code mode: chhota `draw` (ek circle), image.
6. Code mode: video, 30 frames, circle khiskta hua.
7. Code me galti (jaise `NameError`) -> Telegram me step, frame, line.
8. Infinite loop wala code -> 240 sec par timeout error.
9. Moon ko code me badalkar chalana.

## Change log
- 18 Dec 2026: text.py Pango par shift. Dockerfile me Pango + Noto fonts, requirements.txt me PyGObject==3.50.0.

