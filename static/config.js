// Vercel wali website video engine ko yahan dhoondhti hai.
// Jab engine kisi server par live ho, toh uska https:// link yahan
// aur vercel.json ki Content-Security-Policy mein daalo.
// (Engine khud jo page dikhata hai usme ye file apne aap khaali ho jaati hai.)
window.ENGINE = "http://localhost:8765";
