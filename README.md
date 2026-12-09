# Control de Asistencia por Reconocimiento Facial — Servicio Social y Prácticas (Ayuntamiento)

Sistema **100% local y sin dependencia de Internet** (incluyendo estilos CSS locales), ligero y pensado para que **una sola administradora** gestione fácilmente a prestadores de **Servicio Social** y **Prácticas Profesionales** por área del Ayuntamiento en una **PC con Windows sin GPU dedicada** (o macOS para desarrollo).

---

## Características Principales

- **Acceso directo sin login:** Por defecto (`ADMIN_AUTH_ENABLED=false`) no solicita usuario ni contraseña para entrar al panel (`/admin`), ya que solo lo utiliza la administradora en su equipo local.
- **Flujo ultra-sencillo de Registro en el Checador (`/`):**
  - Un botón grande **`📷 Registro`** abre la cámara y escanea el rostro (con escaneo automático inteligente por detección de movimiento para no saturar el CPU).
  - **Alta automática de persona nueva:** Si la cámara detecta a alguien que aún no está registrado, **despliega automáticamente el formulario de alta** pidiendo:
    1. **Nombre(s)**
    2. **Apellidos**
    3. **Ocupación** (`Servicio Social` o `Prácticas`)
    4. **Área donde trabaja** (con autocompletado de áreas del Ayuntamiento)
    Al guardar, almacena su vector biométrico y registra su **Entrada** en el mismo paso.
  - **Botón `✎ Registrar con Nombre` debajo de la cámara:** Si la cámara falla o no reconoce el rostro, permite buscar por nombre/área para registrar Entrada/Salida en 1 clic, o dar de alta a una persona nueva sin cámara.
- **Días hábiles (Lunes a Viernes):** Por defecto (`ONLY_WEEKDAYS=true`), el registro de entradas y salidas solo se permite de **lunes a viernes**, evitando marcas accidentales en fines de semana.
- **Búsqueda por Nombre / Área y Excel en 1 clic (`/admin`):**
  - **Buscador rápido** en el panel principal para encontrar a cualquier persona por nombre o área del Ayuntamiento y **descargar automáticamente su conteo de horas en Excel (`.xlsx`)**.
  - **Descarga de Excel completo** como respaldo visual de la base de datos con 3 hojas: **`Resumen por Alumno`**, **`Detalle Diario`** (incluyendo día de la semana) y **`Resumen por Área`**.
  - **Respaldo seguro de SQLite (`.db`)** en caliente desde el panel (`sqlite3.backup()`, seguro con modo WAL).
  - Gestión completa: alertas de salidas pendientes de días anteriores, re-enrolamiento facial al editar, registro manual y borrado de asistencias erróneas, y prevención de rostros duplicados.
- **Privacidad Biométrica:** Nunca se guardan fotografías crudas en disco ni en la BD; únicamente se guarda el vector matemático normalizado de 512 dimensiones (`InsightFace` + `ONNXRuntime CPU`, sin `dlib`).

---

## Instalación y Uso Rápido

### En Windows (PC del Ayuntamiento)
1. Copia la carpeta `checador_servicio_social` a una ruta sin espacios ni acentos (ejemplo: `C:\ChecadorServicioSocial`).
2. Instala **Python 3.11 o 3.12 (64-bit)** marcando **`Add python.exe to PATH`**.
3. Haz doble clic en **`instalar_windows.bat`** (crea `.env`, entorno virtual `venv`, instala dependencias, inicializa SQLite y descarga el modelo facial).
4. Para el uso diario, haz doble clic en **`iniciar_checador.bat`**. Se abrirá `http://127.0.0.1:8000` automáticamente.

### En macOS
```bash
cd checador_servicio_social
cp .env.example .env
python3.11 -m venv venv
source venv/bin/activate
pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
python init_db.py --preload-model
./iniciar_macos.sh
```

---

## Configuración Personalizable (`.env`)

| Variable | Valor por defecto | Descripción |
| :--- | :--- | :--- |
| `MUNICIPALITY_NAME` | `H. Ayuntamiento Municipal` | Nombre mostrado en encabezados |
| `ADMIN_AUTH_ENABLED` | `false` | `false` = sin login; `true` = activa usuario/contraseña en `/admin` |
| `ONLY_WEEKDAYS` | `true` | `true` = solo permite registros de lunes a viernes |
| `COOLDOWN_MINUTES` | `5` | Minutos mínimos entre registros de la misma persona |
| `MAX_SESSION_HOURS` | `14.0` | Tope de validación para evitar errores al corregir horas |
| `DEFAULT_HORAS_META` | `480` | Meta sugerida para Servicio Social |
| `DEFAULT_HORAS_META_PRACTICAS` | `240` | Meta sugerida para Prácticas Profesionales |
| `CAMERA_MODE` | `browser` | `browser` (WebRTC en navegador) u `opencv` (cámara directa en servidor) |
| `INSIGHTFACE_MODEL` | `buffalo_s` | `buffalo_s` (rápido en CPU sin GPU) o `buffalo_l` (máxima precisión) |
| `LIVENESS_ENABLED` | `true` | Activa/desactiva prueba de vida multi-cuadro |

---

## Pruebas Automatizadas

```bash
pytest -v
```
