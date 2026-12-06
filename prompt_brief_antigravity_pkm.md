# 🍽️ MASTER PROMPT BRIEF: AI Restaurant CCTV Monitoring & Floor Analytics (Hybrid PKM Edition)

> **Instruksi untuk AI Agent (Antigravity):**
> Gunakan dokumen ini sebagai *Single Source of Truth* (sumber kebenaran tunggal). Bangun sistem secara modular, bersih, berjalan **100% lokal** (tanpa API cloud berbayar), dan ikuti seluruh spesifikasi arsitektur, perbaikan bug, serta batasan ruang lingkup di bawah ini tanpa menyimpang.

---

## 1. Peran & Konteks Proyek
Anda adalah Senior Computer Vision & Full-Stack Engineer yang membangun sistem **AI Restaurant CCTV Monitoring & Floor Analytics** untuk proyek **PKM (Program Kreativitas Mahasiswa)**.

Sistem ini mengombinasikan:
1. **Kesederhanaan & kecepatan engine CV** (YOLOv8/YOLO-Small + ByteTrack + Shapely Geofencing + Deterministic State Machine).
2. **Kematangan antarmuka web lokal** (FastAPI + SQLite + React/Vite Dashboard + Browser-based Table Zone Editor + Dukungan RTSP/Video Lokal).

### Tujuan Utama Sistem
1. Memantau okupansi meja dan menghitung durasi duduk pelanggan (*dwell time*) secara *real-time*.
2. Mendeteksi dan menghitung jumlah kunjungan layanan pelayan (*waiter visits*) ke setiap meja.
3. Mengelola siklus status meja (*table turnover*): meja yang ditinggalkan pelanggan otomatis masuk status butuh dibersihkan (`NEEDS_CLEANING`), dan hanya kembali `AVAILABLE` setelah dikonfirmasi staf lewat dashboard.
4. Menyediakan dashboard web lokal yang ringan, informatif, dan siap untuk demo *offline* maupun *live* RTSP CCTV.

---

## 2. Batasan Ruang Lingkup (WAJIB DIPATUHI)

### ✅ Fitur yang HARUS Dibangun
* **Live Monitor Dashboard:** Streaming video beranotasi (*MJPEG*), kartu status tiap meja *real-time*, timer duduk berjalan langsung, dan tombol konfirmasi pembersihan meja (*Confirm Cleaned*).
* **Browser-based Table Setup:** Halaman khusus di web untuk menggambar, mengedit, dan menghapus poligon zona meja langsung di atas *frame* referensi menggunakan HTML5 Canvas (menggantikan jendela OpenCV terpisah).
* **Analytics & Export:** Grafik ringkasan durasi okupansi per meja, total kunjungan pelayan, riwayat sesi duduk, serta tombol ekspor data ke format **JSON** dan **CSV** (untuk kebutuhan analisis data laporan PKM).
* **Multi-Source Video Input:** Mendukung pemutaran file video lokal (`.mp4`) dengan opsi *loop* maupun *live stream* CCTV berbasis protokol **RTSP** (`rtsp://...`).

### ❌ Fitur yang DILARANG Dibangun (Out of Scope)
* **TIDAK ADA QR Guest Check-in** (dibuang untuk penyederhanaan).
* **TIDAK ADA integrasi Cloud AI / LLM / VLM** (tanpa Groq, OpenAI, Hindsight Cloud, atau model VLM di dalam *pipeline* inti).
* **TIDAK ADA ketergantungan Docker** untuk menjalankan aplikasi inti.
* **TIDAK ADA fitur *enterprise* berlebih** seperti *what-if simulation*, manajemen *roster/shift handover*, atau autentikasi multi-role yang rumit.

---

## 3. Tech Stack & Spesifikasi Lingkungan

* **OS Target:** Windows 11 (64-bit), berjalan murni lokal dalam Python Virtual Environment (`venv`).
* **Akselerasi Hardware:** Mendukung **NVIDIA GPU (CUDA)** secara otomatis (`auto`), dengan *fallback* aman ke **CPU**.
* **Backend & Computer Vision (Python 3.10 – 3.12):**
  * `ultralytics` (Model default configurable: `yolov8n.pt` untuk CPU/ringan atau `yolo26s.pt` / `yolov8s.pt` untuk akurasi oklusi tinggi di GPU).
  * `supervision==0.25.1` (**WAJIB DI-PIN** di versi `0.25.1` agar `sv.ByteTrack` kompatibel dan tidak terkena `AttributeError`).
  * `opencv-python`, `numpy`, `shapely`.
  * `fastapi`, `uvicorn[standard]`, `pydantic`, `python-multipart`.
  * `sqlite3` (built-in Python) untuk penyimpanan lokal persisten.
* **Frontend (Node.js 20/22 LTS):**
  * `React` + `TypeScript` + `Vite`.
  * `Tailwind CSS` untuk styling modern & bersih.
  * `lucide-react` untuk ikon.
  * `recharts` untuk grafik analitik.
  * HTML5 Canvas murni (atau `konva`/`react-konva`) untuk editor poligon meja.

---

## 4. Struktur Direktori Proyek

```text
ai-restaurant-monitor-pkm/
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py            # Entry point FastAPI, REST API, & MJPEG stream endpoint
│   │   ├── config.py          # Pengaturan threshold, model, device, & path
│   │   ├── schemas.py         # Pydantic models untuk request/response API
│   │   ├── db.py              # Inisialisasi SQLite & fungsi CRUD log sesi/kunjungan
│   │   ├── detector.py        # Wrapper YOLO (filter khusus class 0 = person)
│   │   ├── tracker.py         # Wrapper sv.ByteTrack + utilitas hitung centroid
│   │   ├── logic.py           # Geofencing Shapely & Deterministic State Machine
│   │   ├── annotator.py       # Menggambar poligon meja, bounding box, & status di frame
│   │   └── pipeline.py        # Background worker thread pembacaan video/RTSP
│   ├── data/                  # Lokasi database SQLite (restaurant.db) & zones.json
│   ├── videos/                # Folder sampel video lokal (.mp4)
│   └── requirements.txt       # Dependensi Python (supervision==0.25.1)
├── frontend/
│   ├── src/
│   │   ├── api/               # Fetch/Axios client ke backend FastAPI (port 8001)
│   │   ├── components/        # TableCard, LiveVideoFeed, PolygonCanvas, Navbar
│   │   ├── pages/
│   │   │   ├── LiveMonitorPage.tsx
│   │   │   ├── TableSetupPage.tsx
│   │   │   └── AnalyticsPage.tsx
│   │   ├── App.tsx
│   │   └── main.tsx
│   └── package.json
├── run_all.bat                # Skrip peluncur 1-klik Windows (Backend + Frontend)
└── README.md                  # Panduan instalasi & penggunaan lokal
```

---

## 5. Spesifikasi Logika Inti & Perbaikan Bug Krusial

AI Agent **wajib** mengimplementasikan seluruh aturan dan perbaikan teknis berikut di `backend/app/`:

### A. Deteksi & Pelacakan Tahan Oklusi (`detector.py` & `tracker.py`)
1. **Filter Kelas:** Hanya deteksi kelas `0` (*person*).
2. **Threshold Deteksi vs. Tracking:**
   * `DETECTION_CONFIDENCE = 0.20` (cukup rendah agar pelanggan duduk yang terhalang meja/kursi tidak hilang).
   * `TRACK_ACTIVATION_THRESH = 0.35` (hanya memulai *track ID* baru jika keyakinan cukup tinggi untuk menghindari *noise*).
   * `TRACK_BUFFER = 30` frame (menjaga ID saat tertutup orang lewat ~1–1.5 detik).
   * `PROCESS_EVERY_N_FRAMES = 2` (dapat dikonfigurasi: jalankan YOLO tiap kelipatan N frame, gunakan ulang hasil *track* terakhir pada frame di antaranya).
3. **Titik Referensi (Centroid):** Gunakan **titik tengah geometris (*centroid*)** dari *bounding box* `( (x1+x2)/2, (y1+y2)/2 )` untuk pengecekan *point-in-polygon*, karena bagian kaki pelanggan di restoran hampir selalu tertutup meja dan kursi.

### B. Koordinat Poligon Ternormalisasi (`0.0` – `1.0`)
* **Wajib:** Semua koordinat zona meja di `zones.json` dan API disimpan dalam bentuk **ternormalisasi (`x / width`, `y / height`)** dengan rentang `0.0` hingga `1.0`.
* Saat melakukan pengecekan `Shapely` atau menggambar di OpenCV, kalikan kembali dengan dimensi `(width, height)` frame video aktual. Ini menjamin zona meja tidak meleset meskipun resolusi video atau kamera berubah.

### C. Pembaruan Logika pada Frame Kosong & Timer Real-Time
1. **Tetap Panggil `logic.update()` Saat 0 Deteksi:** Jangan membungkus `logic.update()` dengan syarat `if len(tracked) > 0`. Jika frame kosong (0 orang), tetap panggil `logic.update()` dengan array kosong agar *grace period* 2 detik tetap berjalan dan sesi duduk tertutup otomatis.
2. **Timer Okupansi Berjalan Real-Time:** Saat mengirim data ke HUD maupun API `/api/state`, durasi okupansi meja harus menghitung:
   `live_occupied_seconds = total_completed_sessions_seconds + current_active_session_elapsed_seconds`
   *(Jangan menunggu pelanggan pergi baru angkanya bertambah dari `0m00s`).*

### D. Deterministic State Machine (`logic.py`)

#### 1. Customer State Machine
* `WALKING` ➔ `AT_TABLE`: Jika *centroid* berada di dalam poligon meja yang sama secara kontinu $\ge$ `CUSTOMER_DWELL_SECONDS` (default: `5.0` detik). Mulai catat sesi okupansi aktif.
* `AT_TABLE` ➔ `WALKING` / `LEFT`: Jika keluar dari poligon meja atau *track* hilang melebihi `LEAVE_GRACE_SECONDS` (default: `2.0` detik). Tutup sesi okupansi dan simpan ke SQLite.

#### 2. Waiter Detection & State Machine (Dengan Perbaikan Bug)
* **Anti False-Positive:** Seseorang otomatis diklasifikasikan sebagai pelayan (`is_waiter = True`) jika dalam `WAITER_OBSERVATION_WINDOW` (`120.0` detik) mengunjungi minimal `3` zona meja berbeda **DAN** bertahan di masing-masing zona tersebut minimal `1.5` detik (mencegah pelanggan yang sekadar lewat di lorong sempit dianggap pelayan).
* **Fix Bug Promosi Status:** Tepat pada saat sebuah *track ID* berubah dari pelanggan menjadi `is_waiter = True`, sistem **WAJIB** segera menutup sesi duduk aktifnya (`_close_occupancy`), membatalkan/menghapusnya dari `current_occupants`, dan mereset status pelanggannya agar statistik meja tidak menggantung.
* **Transisi Pelayan:**
  * `IDLE` ➔ `APPROACHING`: Masuk ke dalam poligon meja.
  * `APPROACHING` ➔ `SERVING`: Bertahan di dalam poligon meja $\ge$ `WAITER_SERVE_SECONDS` (default: `3.0` detik). **Tambah `waiter_visits += 1`** dan simpan log ke SQLite.
  * `SERVING` ➔ `IDLE`: Meninggalkan poligon meja.

#### 3. Table Turnover Lifecycle (Adaptasi Terbaik Proyek 2)
Setiap meja memiliki status operasional eksplisit:
* `AVAILABLE`: Meja kosong dan sudah siap ditempati.
* `OCCUPIED`: Minimal ada 1 pelanggan berstatus `AT_TABLE` di meja tersebut.
* `NEEDS_CLEANING`: Semua pelanggan di meja tersebut telah pergi (melewati *grace period*). **Kamera yang melihat meja kosong TIDAK BOLEH otomatis mengubah status menjadi `AVAILABLE`.**
* `NEEDS_CLEANING` ➔ `AVAILABLE`: Hanya terjadi ketika staf menekan tombol **"Confirm Cleaned"** di dashboard (memanggil `POST /api/tables/{table_id}/clean`), atau jika pelanggan baru langsung duduk kembali maka status kembali menjadi `OCCUPIED`.

---

## 6. Skema Database SQLite (`backend/data/restaurant.db`)

Buat 3 tabel utama saat inisialisasi `db.py`:
1. **`occupancy_sessions`**: `id`, `table_id`, `track_id`, `start_time`, `end_time`, `duration_seconds`, `created_at`.
2. **`waiter_visits`**: `id`, `table_id`, `track_id`, `visit_time`, `duration_seconds`.
3. **`cleaning_logs`**: `id`, `table_id`, `marked_dirty_at`, `cleaned_at`, `cleaning_duration_seconds`.

---

## 7. Kontrak REST API Backend (`http://127.0.0.1:8001`)

| Method | Endpoint | Fungsi |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Cek status server, model aktif, dan device (`cuda`/`cpu`). |
| `GET` | `/api/stream/video` | *MJPEG stream* (`multipart/x-mixed-replace`) video beranotasi *real-time*. |
| `GET` | `/api/stream/snapshot` | Mengambil 1 frame JPEG mentah terbaru untuk latar belakang *Table Setup Editor*. |
| `POST` | `/api/stream/source` | Mengganti sumber video (pilih file di folder `videos/` atau masukkan URL `rtsp://...`) + kontrol Start/Pause/Stop. |
| `GET` | `/api/state` | Mengambil status *real-time* seluruh meja (status, jumlah orang saat ini, timer berjalan, total kunjungan pelayan, FPS). |
| `GET` / `PUT` | `/api/zones` | Membaca dan menyimpan daftar poligon meja ternormalisasi ke `zones.json` & reload otomatis ke `logic.py`. |
| `POST` | `/api/tables/{table_id}/clean` | Konfirmasi staf bahwa meja telah dibersihkan (`NEEDS_CLEANING` ➔ `AVAILABLE`) dan mencatat ke `cleaning_logs`. |
| `GET` | `/api/analytics` | Mengambil ringkasan metrik harian/sesi untuk grafik di halaman Analytics. |
| `GET` | `/api/analytics/export?format=csv` | Unduh laporan sesi okupansi & kunjungan pelayan dalam format CSV atau JSON. |

---

## 8. Panduan Eksekusi Bertahap untuk AI Agent

Kerjakan proyek ini secara berurutan dan verifikasi setiap tahap sebelum lanjut ke tahap berikutnya:

1. **Tahap 1 — Backend CV Core:** Bangun `config.py`, `detector.py`, `tracker.py`, `logic.py`, `annotator.py`, dan `db.py`. Pastikan semua method getter, `finalize()`, perbaikan bug promosi pelayan, dan koordinat ternormalisasi terpasang.
2. **Tahap 2 — FastAPI & Video Pipeline:** Bangun `pipeline.py` (background thread yang *thread-safe*) dan `main.py` dengan CORS aktif untuk `http://localhost:5174` dan `http://127.0.0.1:5174`.
3. **Tahap 3 — Frontend Dashboard (React + Vite):** Bangun 3 halaman (`LiveMonitorPage`, `TableSetupPage`, `AnalyticsPage`) dengan desain bersih, responsif, dan *polling* `/api/state` setiap 1 detik (atau WebSocket).
4. **Tahap 4 — Launcher & Dokumentasi:** Buat `run_all.bat` dan `README.md` agar sistem bisa dijalankan lokal di Windows dengan 1 klik serta mudah didemokan untuk presentasi PKM.