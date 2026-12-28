# Clipping Cuts

Video ka link ya file do, app best moments chun kar taiyaar clips deti hai.

## Chalana
`start.bat` par double click karo. Browser mein http://localhost:8765 khulega.
Chrome/Edge mein "App install karo" dabao toh desktop app ban jayegi.

- **Free AI cuts:** `setup_ai.bat` ek baar chalao (lagbhag 2.5 GB). Qwen3 4B isi PC par chalta hai, koi key nahi, koi kharcha nahi.
- **Claude AI cuts (paid, behtar):** `.env.example` ko `.env` naam se copy karo, `ANTHROPIC_API_KEY` daalo, app dobara start karo.
  Tab video ka transcript (video nahi) Anthropic ko jaata hai. Dono na hon toh basic scoring chalti hai.
- **Phone se (same WiFi):** `start.bat --lan` chalao aur jo link dikhe wo phone mein kholo.
  Link mein secret code hai, kisi aur ko mat do.
- **Speech-to-text:** pehli baar model apne aap download hota hai: NVIDIA GPU ho toh Whisper large-v3-turbo (1.6 GB), warna small (480 MB).

Videos aur clips `C:\Users\<naam>\ClippingCuts\jobs` mein rehti hain.

## Vercel par website
Vercel par sirf `static/` wali website jaati hai. Video ka kaam engine (`app.py`) karta hai, jo Vercel par nahi chal sakta.

1. Vercel mein "Add New > Project" se ye GitHub repo import karo aur Deploy dabao (settings `vercel.json` mein hain).
2. Jo link mile use `.env` mein daalo: `WEB_ORIGIN=https://aapka-link.vercel.app`, phir `start.bat` dobara chalao.
3. Usi computer par Chrome/Edge mein website kholo. Browser "local network" ki permission maange toh Allow karo.

Abhi website usi computer par kaam karti hai jahan engine chal raha hai. Sabke liye live karne ke liye engine ko
ek server par login ke saath chalana hoga, phir uska link `static/config.js` mein dalega.

## Files
- `app.py` server aur job queue
- `fetch.py` models ka download (ruk jaye toh wahin se aage)
- `media.py` download, speech-to-text, FFmpeg render
- `picker.py` cuts chunna (Claude, free AI ya basic)
- `local_ai.py`, `setup_ai.py` PC par chalne wala free AI
- `static/` web app
