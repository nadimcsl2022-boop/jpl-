# JPL ওয়েবসাইট (Jagadishpur Premier League)

## অনলাইনে চালু করা (Render + Neon)
1. github.com-এ একটা repository খুলে এই ফোল্ডারের সব ফাইল আপলোড করুন (templates আর static ফোল্ডারসহ)।
2. neon.tech-এ ফ্রি অ্যাকাউন্ট খুলে একটা প্রজেক্ট বানান। "Connection string" কপি করুন।
3. render.com → New → Web Service → আপনার repository বেছে নিন।
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `gunicorn -w 1 --threads 8 app:app`
4. Environment-এ তিনটা জিনিস যোগ করুন:
   - `ADMIN_PASSWORD` : আপনার শক্ত পাসওয়ার্ড (কমপক্ষে ১২ অক্ষর)
   - `SECRET_KEY` : যেকোনো লম্বা এলোমেলো লেখা
   - `DATABASE_URL` : Neon-এর connection string
5. Deploy চাপুন।

**DATABASE_URL অবশ্যই দিন।** না দিলে Render রিস্টার্ট হলে সব ডেটা মুছে যাবে।

## ব্যবহার
`আপনার-সাইট/login` দিয়ে ঢুকে: দল → ম্যাচ → স্কোর আপডেট।
পয়েন্ট টেবিল আর NRR নিজে থেকেই হিসাব হয়। লাইভ ম্যাচের পেজ ৩০ সেকেন্ড পরপর রিফ্রেশ হয়।

## নিজের কম্পিউটারে চালানো
    pip install flask
    ADMIN_PASSWORD=test1234 python app.py
Windows PowerShell:
    $env:ADMIN_PASSWORD="test1234"; python app.py
তারপর http://localhost:5000
