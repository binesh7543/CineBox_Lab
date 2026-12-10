समझ गया! मोबाइल से कॉपी करने में दिक्कत न हो, इसलिए मैंने पूरे डॉक्यूमेंट को एक ही कोड ब्लॉक (Code Block) में डाल दिया है। आप नीचे दिए गए ब्लॉक के ऊपर "Copy" बटन दबाएं और सीधे अपनी .md फाइल में पेस्ट कर दें।

टोन बिल्कुल नॉर्मल बातचीत वाला (Hinglish) रखा है ताकि पढ़ने में भी आसान लगे।

```markdown
# CineBox Renderer API (Updated Architecture)

**Date:** Thursday, 10 December 2026  
**Time:** 9:33 AM (IST)  
**Version:** 2.0 (Routing, Image Mode & Error Reporting Added)

---

## Step 1: Hamari Har File Ka Kya Kaam Hai? (System Breakdown)

Naye update ke baad hamara system ab modular ho gaya hai. Har file ka apna ek fix kaam hai:

1. **`app.py` (HTTP Server & Gatekeeper):**
   * Ye sabse pehla entry point hai. Bahar se jo bhi request `POST /render` par aati hai, ise ye receive karta hai.
   * Ye Auth Token check karta hai aur data ko aage badhata hai. Agar server level par koi gadbad (jaise galat JSON) hoti hai, toh ye seedha Telegram par error bhej deta hai.

2. **`checking.py` (Decision Maker / Router):**
   * Ye decide karta hai ki rendering kis raste se jayegi.
   * Abhi ye **Image Mode** aur **Video Mode** ko alag-alag pehchanta hai. (Hold wale raste bhi yahi control karega).

3. **`pipeline.py` (Core Manager):**
   * Ye asli manager hai. Ye `checking` se rasta leke kaam shuru karta hai.
   * Agar **Image Mode** hai, toh ye sirf 1 frame render karke seedha Telegram bhej deta hai (fast testing ke liye).
   * Agar **Video Mode** hai, toh ye Cairo se frames banwa kar FFmpeg se video banwata hai.
   * Agar beech mein kahin bhi error aati hai, toh ye use seedha Telegram par bhej deta hai.

4. **`telegram_sender.py` (Delivery Boy):**
   * Iska kaam sirf output bhejna hai. Isme 3 functions hain: Video bhejne ke liye (`send_video`), Image bhejne ke liye (`send_photo`), aur Error message bhejne ke liye (`send_error_message`).

5. **`renderer.py`, `shapes.py`, `text.py` (Drawing Engine - Unchanged):**
   * Ye aapke purane wale hi hain. Ye Cairo ke zariye design (shapes, text, colors) banane ka kaam karte hain. Inhe humne nahi chheda hai.

6. **`ffmpeg_writer.py` (Video Encoder - Unchanged):**
   * Cairo se aane wale raw frames ko le kar FFmpeg ke zariye `.mp4` video banata hai.

---

## Step 2: Abhi Ke Liye System Ko Kaise Use Karenge? (How to Use)

Ab aapke paas system test karne ke do tarike hain: **Image Preview** aur **Full Video**. Aap apne JSON plan mein `meta` ke andar `mode` set karke ise control kar sakte hain.

### 1. Fast Testing (Image Mode)
Agar aap sirf ye dekhna chahte hain ki design kaisa ban raha hai (bina 15-30 second video ka wait kiye), toh apne JSON mein `"mode": "image"` daalein.
**Request Example:**
```json
{
  "meta": {
    "mode": "image",
    "canvas": { "width": 720, "height": 1280 }, 
    "fps": 15
  },
  "world": { ... },
  "plan": [ ... ],
  "frames": [ ... ]
}
```

Result: Aapko turant Telegram par ek PNG Image milegi.

2. Full Video Rendering (Video Mode)

Agar aap pura video banana chahte hain, toh JSON mein "mode": "video" rakhein (ya ise khaali chhod dein, ye default hai).
Request Example:

```json
{
  "meta": {
    "mode": "video",
    "canvas": { "width": 720, "height": 1280 }, 
    "fps": 15
  },
  "world": { ... },
  "plan": [ ... ],
  "frames": [ ... ]
}
```

Result: Aapko Telegram par MP4 Video milega.

3. Error Checking (Every Error -> Output Area)

Ab agar aapka JSON kharab hai, ya Cairo/FFmpeg mein koi problem aati hai, toh server crash nahi hoga. Aapko seedha aapke Telegram chat par ek Error Message (❌ CineBox Error: ...) aa jayega, jisse aapko baar-baar server logs check nahi karne padenge.

---

Step 3: Hold Par Rakhi Gayi Planning (Future Roadmap)

Filhaal hamara focus sirf Raw Rendering System (Direct Line) ko stable karne par hai. Isliye niche diye gaye dono features ko code mein jagah di gayi hai, lekin unhe HOLD par rakha gaya hai:

1. World Library (Story se Automatic Data):
   · Status: ON HOLD
   · Kaise kaam karega: Jab hum JSON mein "use_world_library": true bhejenge, toh system apne aap story ke hisaab se scene generate karega. Abhi ye flag bhejne par system use ignore karke seedha Raw data (Direct Line) se render karega.
2. (video effect) (FFmpeg par alag se Effects):
   · Status: ON HOLD
   · Kaise kaam karega: Jab JSON mein "use_video_effect": true bhejenge, toh video banne ke baad us par alag se effects lagenge. Abhi ke liye Cairo ke andar hi jo basic effects ban rahe hain, wahi kaafi hain. Isliye ise Hold par rakha gaya hai.

```

**Next Step:** 
Ab aap is code ko copy karke apni `.md` file mein save kar lein. Aur phir bina tension ke apne server par naya code test karein! Jab test kar lein, toh mujhe batayein kya result aaya.
