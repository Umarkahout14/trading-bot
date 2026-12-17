# Azure Linux VM (24/7) Deployment Guide

Aapka existing Windows Desktop bot (`run_desktop_bot.bat`) pehle ki tarah hi kaam karega. Azure Linux VM par 24/7 chalane ke liye neeche diye steps follow karein:

## 1. Azure VM Banayein (Free Tier)
- **OS:** Ubuntu 22.04 LTS or 24.04 LTS
- **Size:** `Standard_B1s` (12 months free - 750 hrs/month) ya `Standard_B2ats_v2`
- **Region:** US regions (East US / West US) **select mat karein**. **Japan East**, **Korea Central**, ya **Sweden Central** try karein.

## 2. Binance API Connectivity Check Karein
VM par SSH karne ke baad pehle check karein ke Binance VM ka IP block to nahi kar raha:
```bash
curl -i https://demo-fapi.binance.com/fapi/v1/time
curl -i https://fapi.binance.com/fapi/v1/time
```
Agar `HTTP/2 200` aur `serverTime` mile to region sahi hai. Agar `451` ya `403` aaye to VM doosre region mein banayein.

## 3. Files Upload Karein (Apne Windows PC se)
PowerShell mein:
```powershell
scp -r C:\Users\USMAN-PC\Desktop\TradingBot azureuser@<AZURE_VM_IP>:~/
```
*(Upload ke baad VM par `credentials.dpapi` delete kar sakte hain kyunki woh sirf Windows ke liye hoti hai.)*

## 4. `.env` File Banayein (VM par)
```bash
cd ~/TradingBot
cp .env.example .env
chmod 600 .env
nano .env
```
Apni `BINANCE_API_KEY`, `BINANCE_SECRET_KEY`, aur `GROQ_API_KEY` paste karke save karein (`Ctrl+O`, `Enter`, `Ctrl+X`).

## 5. Manual Test Karein
```bash
python3 ~/TradingBot/app.py --headless --autostart
```
Logs check karne ke baad `Ctrl+C` se band kar dein.

## 6. 24/7 Background Service (`systemd`) Lagayein
Agar aapka VM username `azureuser` nahi hai to `tradingbot.service` mein `User=` aur paths update kar lein, phir:
```bash
sudo cp ~/TradingBot/tradingbot.service /etc/systemd/system/tradingbot.service
sudo systemctl daemon-reload
sudo systemctl enable tradingbot
sudo systemctl start tradingbot
```
Status aur live logs dekhne ke liye:
```bash
sudo systemctl status tradingbot
journalctl -u tradingbot -f
```

## 7. Dashboard Apne Laptop par Dekhein (Secure SSH Tunnel)
Dashboard sirf `127.0.0.1:7860` par bound hota hai taake koi bahar se access na kar sake. Apne Windows PowerShell se yeh chalayein:
```powershell
ssh -L 7860:127.0.0.1:7860 azureuser@<AZURE_VM_IP>
```
Phir apne browser mein `http://127.0.0.1:7860` open karein.
