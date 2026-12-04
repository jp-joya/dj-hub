"""Sharing: biblioteca compartida en la nube (Cloudflare R2).

- `storage.py`: capa de almacenamiento (R2 con boto3, carpeta local para pruebas).
- `cloudflare.py`: API REST de Cloudflare (verificar token, crear bucket y accesos).
- `secrets.py`: llaves cifradas con la cuenta de Windows (DPAPI) y cifrado para los miembros.
- `index.py`: hash SHA-256 de cada canción local, recalculado solo si cambia.
- `sync.py`: el motor (comparar, subir, bajar, descartar, vigilar). No depende de la interfaz.
"""
