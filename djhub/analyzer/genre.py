"""Subgénero con MAEST (MTG-UPF): 400 estilos de la taxonomía de Discogs.

Modelo: mtg-upf/discogs-maest-30s-pw-73e-ts (licencia CC BY-NC-SA 4.0, uso no comercial).
Se descarga solo la primera vez (~350 MB) en la caché de Hugging Face.
El extractor de espectrograma está replicado acá para no ejecutar código remoto.
"""
import json
import os
from pathlib import Path

import numpy as np

MODEL_ID = "mtg-upf/discogs-maest-30s-pw-73e-ts"
SR = 16000
N_FFT = 512
HOP = 256
N_MELS = 96
MAX_FRAMES = 1876          # ~30 s
MEAN, STD = 2.06755686098554, 1.268292820667291
WIN_S = 30.0

_model = None
_device = None
_mel = None
_window = None


def _features(wave):
    """Réplica de MAESTFeatureExtractor: log10(1+1e4*mel) normalizado."""
    global _mel, _window
    from transformers.audio_utils import mel_filter_bank, spectrogram, window_function
    if _mel is None:
        _window = window_function(N_FFT, "hann")
        _mel = mel_filter_bank(num_frequency_bins=N_FFT // 2 + 1, num_mel_filters=N_MELS,
                               min_frequency=0, max_frequency=SR / 2, sampling_rate=SR,
                               norm="slaney", mel_scale="slaney")
    m = spectrogram(wave.astype(np.float32), _window, frame_length=N_FFT, hop_length=HOP,
                    power=2.0, mel_filters=_mel, log_mel=None, pad_mode="constant",
                    mel_floor=1e-30).T
    m = np.log10(1 + m * 10000)
    if m.shape[0] < MAX_FRAMES:
        m = np.pad(m, ((0, MAX_FRAMES - m.shape[0]), (0, 0)))
    m = m[:MAX_FRAMES]
    return ((m - MEAN) / (STD * 2)).astype(np.float32)


ONNX_DIR = None            # carpeta donde guardar maest.onnx (la fija analizar.py)
_backend = None           # "torch" o "onnx"
_labels = None


def _onnx_session(providers):
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.enable_mem_pattern = False            # requerido por DirectML
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    return ort.InferenceSession(str(Path(ONNX_DIR) / "maest.onnx"), so, providers=providers)


def _export_onnx(model):
    """Exporta MAEST a ONNX una sola vez (CPU, ~1 min) para correrlo con DirectML."""
    import torch

    class Logits(torch.nn.Module):
        def __init__(self, m):
            super().__init__()
            self.m = m

        def forward(self, x):
            return self.m(input_values=x).logits

    out = Path(ONNX_DIR) / "maest.onnx"
    x = torch.zeros(2, MAX_FRAMES, N_MELS)
    w = Logits(model.float().cpu().eval())
    try:
        torch.onnx.export(w, (x,), str(out), input_names=["input_values"], output_names=["logits"],
                          dynamic_axes={"input_values": {0: "b"}, "logits": {0: "b"}},
                          opset_version=17, dynamo=False)
    except Exception:
        torch.onnx.export(w, (x,), str(out), input_names=["input_values"], output_names=["logits"],
                          dynamic_shapes=({0: torch.export.Dim("b", min=1, max=16)},), dynamo=True)
    labels = {int(k): v for k, v in model.config.id2label.items()}
    (Path(ONNX_DIR) / "maest_labels.json").write_text(json.dumps(labels), encoding="utf-8")


def _dml_provider():
    forced = os.environ.get("DJHUB_ORT_PROVIDER")  # pruebas
    try:
        import onnxruntime as ort
    except ImportError:
        return None
    if forced:
        return forced
    return "DmlExecutionProvider" if "DmlExecutionProvider" in ort.get_available_providers() else None


def load_model(model=None):
    """Elige backend: CUDA/XPU con PyTorch, o DirectML (AMD y cualquier GPU DX12) con ONNX Runtime."""
    global _model, _device, _backend, _labels
    if _model is not None:
        return _model
    import torch
    gpu_torch = torch.cuda.is_available() or (hasattr(torch, "xpu") and torch.xpu.is_available())
    prov = None if gpu_torch or ONNX_DIR is None else _dml_provider()
    if prov:
        onnx_path = Path(ONNX_DIR) / "maest.onnx"
        if not onnx_path.exists():
            print("  Preparando el modelo para tu GPU (solo la primera vez, ~1-2 min)...", flush=True)
            if model is None:
                from transformers import AutoModelForAudioClassification
                model = AutoModelForAudioClassification.from_pretrained(MODEL_ID)
            _export_onnx(model)
        _labels = {int(k): v for k, v in json.loads(
            (Path(ONNX_DIR) / "maest_labels.json").read_text(encoding="utf-8")).items()}
        _model = _onnx_session([prov, "CPUExecutionProvider"])
        _backend = "onnx"
        _device = "GPU (DirectML)" if prov == "DmlExecutionProvider" else prov
        return _model
    if model is None:
        from transformers import AutoModelForAudioClassification
        model = AutoModelForAudioClassification.from_pretrained(MODEL_ID)
    if torch.cuda.is_available():
        _device = "cuda"
    elif hasattr(torch, "xpu") and torch.xpu.is_available():
        _device = "xpu"   # Intel Arc
    elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        _device = "mps"   # Apple Silicon
    else:
        _device = "cpu"
    _model = model.to(_device).eval()
    if _device == "cuda":
        _model = _model.half()
    _labels = model.config.id2label
    _backend = "torch"
    return _model


def windows(y16, centers):
    """Ventanas de 30 s centradas en los momentos dados (segundos)."""
    n = int(WIN_S * SR)
    out = []
    for c in centers:
        a = int(max(0, min(len(y16) - n, c * SR - n / 2)))
        w = y16[a:a + n]
        if len(w) >= SR * 5:
            out.append(w)
    return out or [y16[:n]]


def classify(y16, centers, top=5):
    model = load_model()
    feats = np.stack([_features(w) for w in windows(y16, centers)])
    if _backend == "onnx":
        logits = model.run(None, {"input_values": feats})[0]
        probs = (1 / (1 + np.exp(-logits))).mean(0)
    else:
        import torch
        x = torch.from_numpy(feats).to(_device)
        if _device == "cuda":
            x = x.half()
        with torch.no_grad():
            probs = torch.sigmoid(model(input_values=x).logits.float()).mean(0).cpu().numpy()
    idx = np.argsort(-probs)[:top]
    res = []
    for i in idx:
        lab = _labels[int(i)]
        genero, _, estilo = lab.partition("---")
        res.append({"estilo": estilo or lab, "genero": genero, "prob": round(float(probs[i]), 3)})
    return res


def label_for_tags(res, max_estilos=2, rel=0.5):
    """'Hard Techno / Schranz': los estilos que valen al menos `rel` del primero."""
    if not res:
        return ""
    keep = [r["estilo"] for r in res[:max_estilos] if r["prob"] >= rel * res[0]["prob"]]
    return " / ".join(keep)
