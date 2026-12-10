

---

CineBox Renderer API (Updated Architecture)

तारीख: गुरुवार, 10 दिसंबर 2026
समय: सुबह 9:33 AM (IST)
वर्जन: 2.0 (Routing, Image Mode & Error Reporting Added)

---

Step 1: हमारी हर फाइल का क्या काम है और कैसे काम कर रही है?

नए अपडेट के बाद हमारा सिस्टम मॉड्यूलर (Modular) हो गया है। अब हर फाइल का एक तय काम है:

1. app.py (HTTP Server & Gatekeeper):
   · यह सबसे पहला एंट्री पॉइंट है। बाहर से जो भी URL (POST /render) पर रिक्वेस्ट आती है, इसे यह रिसीव करता है।
   · यह टोकन (Auth) चेक करता है और डेटा को अगले स्टेप पर भेजता है। अगर सर्वर लेवल पर कोई गलती (जैसे गलत JSON) होती है, तो यह सीधे टेलीग्राम पर एरर भेजता है।
2. checking.py (Decision Maker / Router):
   · यह तय करता है कि रेंडरिंग किस रास्ते से जाएगी।
   · फिलहाल यह Image Mode और Video Mode को अलग-अलग पहचानता है। (Hold वाले रास्तों को भी यही कंट्रोल करेगा)।
3. pipeline.py (Core Manager):
   · यह असली मैनेजर है। यह checking से रास्ता लेकर काम शुरू करता है।
   · अगर Image Mode है, तो यह सिर्फ 1 फ्रेम रेंडर करके सीधे टेलीग्राम भेज देता है (जल्दी टेस्टिंग के लिए)।
   · अगर Video Mode है, तो यह Cairo से फ्रेम्स बनवाकर FFmpeg से वीडियो बनवाता है।
   · अगर बीच में कहीं भी एरर आती है, तो यह उसे सीधे टेलीग्राम पर भेजता है।
4. telegram_sender.py (Delivery Boy):
   · इसका काम सिर्फ आउटपुट भेजना है। इसमें 3 फंक्शन हैं: वीडियो भेजने के लिए (send_video), इमेज भेजने के लिए (send_photo), और एरर मैसेज भेजने के लिए (send_error_message)।
5. renderer.py, shapes.py, text.py (Drawing Engine - Unchanged):
   · ये आपके पुराने वाले ही हैं। ये Cairo के जरिए डिजाइन (आकार, टेक्स्ट, रंग) बनाने का काम करते हैं। इन्हें हमने नहीं छेड़ा है।
6. ffmpeg_writer.py (Video Encoder - Unchanged):
   · Cairo से आने वाले रॉ फ्रेम्स को लेकर FFmpeg के जरिए .mp4 वीडियो बनाता है।

---

Step 2: अभी के लिए सिस्टम को कैसे यूज़ करेंगे?

अब आपके पास सिस्टम टेस्ट करने के दो तरीके हैं: Image Preview और Full Video। आप अपने JSON प्लान में meta के अंदर mode सेट करके इसे कंट्रोल कर सकते हैं।

1. तेज़ टेस्टिंग (Image Mode)

अगर आप सिर्फ यह देखना चाहते हैं कि डिज़ाइन कैसा बन रहा है (बिना 15-30 सेकंड वीडियो का इंतज़ार किए), तो अपने JSON में "mode": "image" डालें।
Request Example:

```bash
curl -X POST https://<your-service>.onrender.com/render \
  -H "Content-Type: application/json" \
  -H "X-Auth-Token: my-super-secret" \
  -d '{
    "meta": {
      "mode": "image",
      "canvas": { "width": 720, "height": 1280 }, 
      "fps": 15
    },
    "world": { ... },
    "plan": [ ... ],
    "frames": [ ... ]
  }'
```

रिजल्ट: आपको तुरंत टेलीग्राम पर एक PNG इमेज मिलेगी।

2. पूरा वीडियो बनाना (Video Mode)

अगर आप पूरा वीडियो बनाना चाहते हैं, तो JSON में "mode": "video" रखें (या इसे खाली छोड़ दें, यह डिफ़ॉल्ट है)।
Request Example:

```bash
curl -X POST https://<your-service>.onrender.com/render \
  -H "Content-Type: application/json" \
  -H "X-Auth-Token: my-super-secret" \
  -d '{
    "meta": {
      "mode": "video",
      "canvas": { "width": 720, "height": 1280 }, 
      "fps": 15
    },
    "world": { ... },
    "plan": [ ... ],
    "frames": [ ... ]
  }'
```

रिजल्ट: आपको टेलीग्राम पर MP4 वीडियो मिलेगा।

3. एरर चेकिंग (Every Error -> Output Area)

अब अगर आपका JSON ख़राब है, या Cairo/FFmpeg में कोई प्रॉब्लम आती है, तो सर्वर क्रैश नहीं होगा। आपको सीधे आपके टेलीग्राम चैट पर एक एरर मैसेज (❌ CineBox Error: ...) आ जाएगा, जिससे आपको बार-बार सर्वर लॉग्स चेक नहीं करने पड़ेंगे।

---

Step 3: Hold पर रखी गई प्लानिंग (Future Roadmap)

फिलहाल हमारा फोकस सिर्फ Raw Rendering System (Direct Line) को स्टेबल करने पर है। इसलिए नीचे दिए गए दोनों फीचर्स को कोड में जगह दी गई है, लेकिन उन्हें HOLD पर रखा गया है:

1. World Library (स्टोरी से ऑटोमैटिक डेटा):
   · स्टेटस: Hold
   · कैसे काम करेगा: जब हम JSON में "use_world_library": true भेजेंगे, तो सिस्टम अपने आप स्टोरी के हिसाब से सीन जनरेट करेगा। अभी यह फ्लैग भेजने पर सिस्टम उसे इग्नोर करके सीधे Raw डेटा (Direct Line) से रेंडर करेगा।
2. (video effect) (FFmpeg पर अलग से इफेक्ट्स):
   · स्टेटस: Hold
   · कैसे काम करेगा: जब JSON में "use_video_effect": true भेजेंगे, तो वीडियो बनने के बाद उस पर अलग से इफेक्ट्स लगेंगे। अभी के लिए Cairo के अंदर ही जो बेसिक इफेक्ट्स बन रहे हैं, वही काफी हैं। इसलिए इसे होल्ड पर रखा गया है।

---

💡
