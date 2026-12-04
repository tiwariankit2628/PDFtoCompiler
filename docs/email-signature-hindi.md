# Branded email — 3 tarike (aur kaunsa kab)

WeDecodes wala screenshot **Gmail signature nahi** hai. Wo unki website ke contact form ka **auto-reply template** hai — pehchaan: `[Type your custom reply message here...]` placeholder aur neeche corporate footer.

Tumhe bhi same look chahiye to teen alag cheezein hain, teeno ka kaam alag hai:

| # | Kya | Kahan dikhta hai | Kitna kaam |
|---|---|---|---|
| 1 | **Gmail signature** | Tumhare `pariksharasupport@gmail.com` se jaane wale har mail ke neeche | 5 minute |
| 2 | **Website form ka auto-reply** | Jab koi contact form bhare, use jaane wala mail | 30 minute (code) |
| 3 | **Site ke apne mails** (verification code, payment receipt) | Student ko site se jaane wale mails | code change |

---

## 1. Gmail signature (aaj hi kar lo)

**File:** `docs/email-signature.html`

**Steps:**
1. `docs/email-signature.html` ko **Chrome me kholo** (file par right click → Open with → Chrome)
2. Neeche wale white box par click karo → `Ctrl+A` → `Ctrl+C`
   (yahi asli signature hai — upar ka hint text copy mat karna)
3. Gmail kholo → **Settings** (gear) → **See all settings** → **General** tab
4. Neeche **Signature** section → **Create new** → naam `Parikshara` → box me `Ctrl+V`
5. Neeche **Save Changes**

**Zaroori:** signature me logo ka URL `https://parikshara.in/static/brand/parikshara-logo.png` hai. Pehle browser me ye URL kholo —
- Logo dikha → sab theek, signature me bhi dikhega
- Nahi dikha → logo ka file upload karna padega (Gmail me image insert), ya PNG ka sahi path dena hoga

**Dhyan:**
- Gmail signature **mobile app** me dikhta hai, par thoda simple ho jata hai
- Signature sirf **naye mail aur reply** par lagta hai, purane mails par nahi
- `From` naam badalna ho to: Settings → Accounts → "Send mail as" → edit

---

## 2. Website contact form ka auto-reply (WeDecodes jaisa)

Abhi tumhara contact page **Gmail compose link** kholta hai (`mailto:` / Gmail web). Uska matlab koi auto-reply nahi jata.

Auto-reply chahiye to ek chhota form chahiye jo:
1. Message ko tumhare email par bheje
2. Bhejne wale ko branded "Thank you, we got your message" mail bheje
3. Spam se bachne ke liye rate limit + honeypot

Ye site me add karna padega — bolo to bana dunga (Django form + HTML template + SMTP se send).

---

## 3. Site ke apne mails — abhi plain text hain

Abhi student ko jo mail jata hai (verification code) wo **plain text** hai:

```
Your PARIKSHARA verification code is 123456

Enter it on the verification page...
```

Isko branded HTML banana behtar hai — same look jaisa signature me hai: logo, coral line, bada code, ek button.

**Kyun matter karta hai:** verification mail pehla impression hai. Plain mail spam jaisa lagta hai, aur log code dhundne ke bajaye mail band kar dete hain.

Ye main bana sakta hoon — isme ye hoga:
- `templates/emails/base_email.html` — ek hi branded wrapper (logo + coral line + footer)
- `templates/emails/verification_code.html` — bada code, "link kholo" button
- `templates/emails/payment_receipt.html` — paisa katne ke baad receipt (abhi kya jata hai, check karna hoga)
- Text version bhi saath (jo mail client HTML na dikhaye)

---

## Kya nahi karna

- Signature me **bade banner** mat dalo (screenshot wala 6-inch card mobile par poora screen kha jata hai) — 520px width rakho
- Signature me **2 se zyada links** nahi — Gmail spam score badhta hai
- Kisi aur ki company ka template copy karke naam badalna — trademark ka issue ban sakta hai
- Bulk/promotional mail Gmail se mat bhejo (daily limit ~100–150 aur spam flag), uske liye proper service chahiye

---

## Sabse pehla kaam

1. `docs/email-signature.html` Chrome me kholo
2. Copy karke Gmail signature me paste karo, save
3. Khud ko ek test mail bhejo, mobile par kholke dekho ki theek dikh raha hai
