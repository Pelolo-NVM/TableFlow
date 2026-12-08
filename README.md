# TableFlow PKM — AI Restaurant CCTV Monitoring & Floor Analytics

Sistem pemantauan okupansi meja restoran dan analitik lantai berbasis **Computer Vision 100% Lokal** untuk proyek **PKM (Program Kreativitas Mahasiswa)**.

## Fitur Utama
- **Live Monitor Dashboard:** Video beranotasi real-time (MJPEG), kartu status tiap meja (`AVAILABLE`, `OCCUPIED`, `NEEDS_CLEANING`), timer okupansi berjalan langsung (*live dwell time*), jumlah kunjungan pelayan (*waiter visits*), dan tombol **Confirm Cleaned**.
- **Browser-based Table Setup:** Editor poligon zona meja interaktif berbasis HTML5 Canvas di atas *frame* snapshot kamera dengan koordinat ternormalisasi (`0.0`–`1.0`).
- **Analytics & Export:** Ringkasan okupansi dan kunjungan pelayan dalam grafik `Recharts`, tabel metrik per meja, serta ekspor laporan ke **CSV** dan **JSON**.
- **Multi-Source Video Input:** Mendukung file video lokal (`.mp4`) dengan opsi *loop* maupun *live stream* **RTSP CCTV** (`rtsp://...`).

## Prasyarat Lingkungan (Windows 11)
- **Python 3.10 – 3.12** (disarankan 3.12 via `uv` atau installer resmi Python)
- **Node.js 20 / 22 LTS**
- *(Opsional)* GPU NVIDIA dengan driver CUDA untuk akselerasi inferensi YOLO otomatis (`DEVICE = auto`)

## Instalasi Lokal

### 1. Setup Backend (`backend/`)
Masuk ke folder `backend`:
```powershell
cd backend
```

Buat virtual environment Python 3.12 dan instal dependensi (`supervision==0.25.1` ter-pin):
```powershell
# Menggunakan Python 3.12 standar:
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Atau menggunakan uv (cepat):
uv venv .venv --python 3.12
uv pip install --python .\.venv\Scripts\python.exe -r requirements.txt
```

*(Opsional CUDA GPU)* Jika PyTorch terinstal versi CPU dan Anda memiliki GPU NVIDIA:
```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade torch torchvision --index-url https://download.pytorch.org/whl/cu124
```

Letakkan sampel video `.mp4` ke folder `backend/videos/` (atau upload langsung dari tombol **Upload .mp4** di halaman Live Monitor).

### 2. Setup Frontend (`frontend/`)
```powershell
cd ..\frontend
npm install
```

## Menjalankan Aplikasi (1-Klik Windows)
Jalankan dari root folder proyek:
```powershell
.\run_all.bat
```
Atau jalankan manual di dua terminal terpisah:
- **Backend:** `cd backend && .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001`
- **Frontend:** `cd frontend && npm run dev`

Akses aplikasi di browser: **http://127.0.0.1:5174**

## Alur Demo PKM
1. Buka **Live Monitor**, pilih atau upload file `.mp4` (atau masukkan URL `rtsp://...`), lalu klik **Start Stream**.
2. Buka **Table Setup**, klik **Refresh Snapshot**, lalu gambar poligon untuk setiap meja (**Draw New Table** ➔ klik titik sudut ➔ **Finish Polygon** ➔ **Save Zones**).
3. Kembali ke **Live Monitor** untuk memantau deteksi pelanggan (`CUST [AT_TABLE]`), timer okupansi berjalan langsung, klasifikasi pelayan otomatis (`WAITER [SERVING]`), serta status `NEEDS_CLEANING` yang menunggu tombol **Confirm Cleaned**.
4. Buka **Analytics & Export** untuk melihat grafik rekapitulasi dan mengunduh file `.csv` atau `.json` untuk laporan PKM.
