"""One brain status (fix F1): ready | warming | offline(why), said once per change, cheap to check."""

import time

import pytest
from catalog_fixture import CATALOG
from store_fixture import QWEN35, put_model

from nova.brain.llm import LLMError, Loader
from nova.brain.status import NO_FILES, UPDATED, Found, Status, assess, on_disk
from nova.config import Llm
from nova.events import BRAIN_OFFLINE, BRAIN_SHORT, BrainStatus

DISK = Found(exe=True, cuda=True, gpu=True, installed=True, stored=("qwen3.5:4b",), wanted=("qwen3.5:4b",))


def found(**changes):
    from dataclasses import replace

    return replace(DISK, **changes)


# --- assess: what the checks found -> one status ------------------------------------------------------------------


def test_files_on_disk_mean_ready_without_ollama():
    assert assess("auto", DISK) == BrainStatus("ready", "llama-server from disk")
    assert assess("llama-server", DISK) == BrainStatus("ready", "llama-server from disk")


def test_a_missing_exe_or_cuda_folder_is_ollamas_update():
    assert assess("auto", found(exe=False)) == BrainStatus("offline", UPDATED)
    assert assess("auto", found(cuda=False)) == BrainStatus("offline", UPDATED)
    assert assess("auto", found(cuda=False, gpu=False)).state == "ready"  # no NVIDIA GPU: the CPU path needs no CUDA
    assert "isn't installed" in assess("auto", found(exe=False, installed=False)).why


def test_no_model_files_says_what_to_pull():
    status = assess("auto", found(stored=()))
    assert status.state == "offline" and status.why == NO_FILES.format(model="qwen3.5:4b")


def test_ollama_answers_when_the_disk_cant_and_the_runtime_lets_it():
    assert assess("auto", found(exe=False, ollama=True)) == BrainStatus("ready", "Ollama")
    assert assess("auto", found(stored=(), ollama=True)) == BrainStatus("ready", "Ollama")
    assert assess("llama-server", found(exe=False, ollama=True)).state == "offline"  # no fallback by choice


def test_ollama_runtime_depends_on_ollama_only():
    assert assess("ollama", found(exe=False, stored=())) == BrainStatus("ready", "Ollama")  # not asked yet
    assert assess("ollama", found(ollama=True)) == BrainStatus("ready", "Ollama")
    assert assess("ollama", found(ollama=False)) == BrainStatus("offline", "Ollama isn't running")


def test_the_line_the_tray_and_doctor_show():
    assert BrainStatus("ready", "llama-server from disk").line == "Brain ready (llama-server from disk)"
    assert BrainStatus("warming", "llama-server from disk").line == "Brain warming up (llama-server from disk)"
    assert BrainStatus("offline", UPDATED).line == f"{BRAIN_OFFLINE} ({UPDATED})"
    assert BRAIN_OFFLINE == "Brain offline: simple commands still work"


# --- Status: the checks over time ---------------------------------------------------------------------------------


class Probes:
    def __init__(self, disk=DISK, ollama=False, runtime="auto"):
        self.disk = disk
        self.ollama = ollama
        self.runtime = runtime
        self.disk_checks = 0
        self.ollama_asks = 0
        self.published = []

    def status(self):
        return Status(self._disk, lambda: self.runtime, self._ollama, self.published.append)

    def _disk(self):
        self.disk_checks += 1
        return self.disk

    def _ollama(self):
        self.ollama_asks += 1
        return self.ollama


def test_an_event_only_when_the_status_changes():
    probes = Probes()
    status = probes.status()
    status.check()
    status.check()
    assert probes.published == [BrainStatus("ready", "llama-server from disk")]
    probes.disk = found(exe=False)
    status.check()
    status.check()
    assert probes.published[1:] == [BrainStatus("offline", UPDATED)]


def test_ollama_is_asked_only_when_the_disk_isnt_enough():
    probes = Probes()
    probes.status().check()
    assert probes.ollama_asks == 0
    probes = Probes(disk=found(exe=False), ollama=True)
    status = probes.status()
    assert status.check() == BrainStatus("ready", "Ollama") and probes.ollama_asks == 1


def test_a_request_while_ready_checks_nothing():
    probes = Probes()
    status = probes.status()
    status.check()
    assert [status.gate() for _ in range(5)] == [None] * 5
    assert probes.disk_checks == 1 and probes.ollama_asks == 0


def test_a_request_while_offline_rechecks_the_disk_but_never_the_network():
    probes = Probes(disk=found(exe=False))
    status = probes.status()
    status.check()  # the background check asked Ollama once: not running
    asked = probes.ollama_asks
    assert status.gate() == BRAIN_OFFLINE and status.gate() == BRAIN_OFFLINE
    assert probes.disk_checks == 3 and probes.ollama_asks == asked
    probes.disk = DISK  # he reinstalled: the next request finds it
    assert status.gate() is None
    assert probes.published[-1] == BrainStatus("ready", "llama-server from disk")


def test_the_first_request_checks_once_when_nothing_has_yet():
    probes = Probes(disk=found(stored=()))
    status = probes.status()
    assert status.gate() == BRAIN_OFFLINE and probes.ollama_asks == 1  # Ollama asked once, ever
    status.gate()
    assert probes.ollama_asks == 1


def test_the_background_check_notices_ollama_starting():
    probes = Probes(disk=found(stored=()))
    status = probes.status()
    status.check()
    probes.ollama = True
    assert status.check() == BrainStatus("ready", "Ollama")
    assert status.gate() is None


def test_loading_is_warming_until_the_last_load_ends():
    probes = Probes()
    status = probes.status()
    status.check()
    with status.loading():
        with status.loading():
            assert status.now == BrainStatus("warming", "llama-server from disk")
        assert status.now.state == "warming"
    assert status.now.state == "ready"
    assert [s.state for s in probes.published] == ["ready", "warming", "ready"]


# --- on_disk: the cheap checks themselves --------------------------------------------------------------------------


def test_on_disk_finds_the_exe_the_cuda_folder_and_the_models(tmp_path):
    lib = tmp_path / "Ollama" / "lib" / "ollama"
    (lib / "cuda_v13").mkdir(parents=True)
    (lib / "llama-server.exe").write_bytes(b"MZ")
    root = tmp_path / "models"
    put_model(root, "qwen3.5:4b", config=QWEN35, layers=[("model", b"gguf")])
    llm = Llm(gpu_model="qwen3.5:4b", cpu_model="qwen3.5:2b-q4_K_M")
    got = on_disk(llm, lib=lib, root=root, vram=lambda: 6.0)
    assert got == Found(exe=True, cuda=True, gpu=True, installed=True, stored=("qwen3.5:4b",),
                        wanted=("qwen3.5:4b", "qwen3.5:2b-q4_K_M"))
    (lib / "llama-server.exe").unlink()
    gone = on_disk(llm, lib=lib, root=root, vram=lambda: None)
    assert not gone.exe and gone.installed and not gone.gpu
    assert not on_disk(llm, lib=tmp_path / "nowhere" / "lib" / "ollama", root=root, vram=lambda: None).installed


def test_on_disk_is_quick(tmp_path):
    root = tmp_path / "models"
    put_model(root, "qwen3.5:4b", config=QWEN35, layers=[("model", b"gguf")])
    llm = Llm(gpu_model="qwen3.5:4b", cpu_model="qwen3.5:2b-q4_K_M")
    on_disk(llm, lib=tmp_path, root=root, vram=lambda: 6.0)
    began = time.perf_counter()
    for _ in range(10):
        on_disk(llm, lib=tmp_path, root=root, vram=lambda: 6.0)
    assert (time.perf_counter() - began) / 10 < 0.02


# --- Tier 1 while offline -----------------------------------------------------------------------------------------


class Offline:
    """A status stuck offline."""

    now = BrainStatus("offline", UPDATED)
    offline = True

    def gate(self):
        return BRAIN_OFFLINE

    def loading(self):
        raise AssertionError("nothing loads while offline")


class Untouchable:
    url = "http://127.0.0.1:1"

    def __getattr__(self, name):
        raise AssertionError(f"offline Tier 1 called the client: {name}")


class NoGovernor:
    current = None

    def __getattr__(self, name):
        raise AssertionError(f"offline Tier 1 asked the governor: {name}")


def offline_tier1(warming=lambda: None):
    from nova.brain.tier1 import Tier1

    return Tier1(Untouchable(), NoGovernor(), lambda: Llm(), lambda: CATALOG, loader=Loader(Untouchable()),
                 warming=warming, status=Offline())


def test_offline_tier1_answers_at_once_with_the_note():
    from nova.brain.tier1 import Seen

    said = []
    t = offline_tier1(warming=lambda: said.append("warming"))
    began = time.perf_counter()
    thought = t.think("can you get canvas up for me", Seen())
    assert (time.perf_counter() - began) < 0.05
    assert thought.data is None and thought.error == BRAIN_OFFLINE and said == []


def test_offline_tier1_never_preloads():
    t = offline_tier1()
    t.preload("key")
    t.keep_warm()
    time.sleep(0.1)  # a background load would have hit Untouchable / NoGovernor and logged an exception


@pytest.mark.parametrize("ok", [True, False])
def test_a_load_through_tier1_is_warming(ok):
    from test_tier1 import FakeGovernor, FakeOllama

    from nova.brain.tier1 import Seen, Tier1

    probes = Probes()
    status = probes.status()
    status.check()
    client = FakeOllama("qwen35", resident=())
    if not ok:
        client.load_error = LLMError("boom")

    t = Tier1(client, FakeGovernor(), lambda: Llm(), lambda: CATALOG, loader=Loader(client), status=status)
    t.think("make this window bigger", Seen())
    states = [s.state for s in probes.published]
    assert states == ["ready", "warming", "ready"] and status.now.state == "ready"


# --- the island says it once per change ----------------------------------------------------------------------------


def test_the_island_says_the_note_in_full_once_per_change():
    from nova.events import CommandFinished, SpeechReady
    from nova.island.view import View, reduce

    view = reduce(View(), SpeechReady(True, "parakeet"))
    view = reduce(view, BrainStatus("offline", UPDATED))
    view = reduce(view, CommandFinished(False, BRAIN_OFFLINE))
    assert view.result == BRAIN_OFFLINE
    view = reduce(view, CommandFinished(False, BRAIN_OFFLINE))
    assert view.result == BRAIN_SHORT
    view = reduce(view, CommandFinished(True, "Opened Chrome"))  # Tier 0 still works
    view = reduce(view, CommandFinished(False, BRAIN_OFFLINE))
    assert view.result == BRAIN_SHORT
    view = reduce(view, BrainStatus("ready", "llama-server from disk"))
    view = reduce(view, BrainStatus("offline", NO_FILES.format(model="qwen3.5:4b")))
    view = reduce(view, CommandFinished(False, BRAIN_OFFLINE))
    assert view.result == BRAIN_OFFLINE  # a new change: said in full again


# --- the tray says the same line -----------------------------------------------------------------------------------


def test_tray_tooltip_carries_the_brain_line():
    from nova.tray import tooltip

    assert tooltip(True, None) == "Nova - on"
    assert tooltip(False, BrainStatus("ready", "llama-server from disk")) == (
        "Nova - off\nBrain ready (llama-server from disk)")
    assert BRAIN_OFFLINE in tooltip(True, BrainStatus("offline", UPDATED))


# --- no flicker: a warm-up of a resident model isn't a load (fix F1b) ----------------------------------------------


def _tier1_with(status, client):
    from test_tier1 import FakeGovernor

    from nova.brain.tier1 import Tier1

    governor = FakeGovernor()
    governor.current = governor.choose()  # the model in use, for keep_warm(only_if_resident=True)
    return Tier1(client, governor, lambda: Llm(), lambda: CATALOG, loader=Loader(client), status=status)


@pytest.mark.parametrize("how", ["warm", "preload", "keep_warm"])
def test_a_warm_up_of_a_resident_model_publishes_no_status(how):
    from test_tier1 import FakeOllama

    probes = Probes()
    status = probes.status()
    status.check()
    t = _tier1_with(status, FakeOllama("qwen35"))  # both models resident
    if how == "warm":
        t.warm()
    elif how == "preload":
        t.preload("wake")
    else:
        t.keep_warm(only_if_resident=True)
    time.sleep(0.2)  # preload and keep_warm run in the background
    assert [s.state for s in probes.published] == ["ready"]  # the first check only: no "warming" round trip


def test_a_warm_up_of_a_cold_model_is_still_warming():
    from test_tier1 import FakeOllama

    probes = Probes()
    status = probes.status()
    status.check()
    _tier1_with(status, FakeOllama("qwen35", resident=())).warm()
    assert [s.state for s in probes.published] == ["ready", "warming", "ready"]


# --- one model pulled: ready on that device (fix F1b) ---------------------------------------------------------------


BOTH = ("qwen3.5:4b", "qwen3.5:2b-q4_K_M")  # llm.device auto: GPU model first


def test_only_the_cpu_model_pulled_is_ready_cpu_only():
    status = assess("auto", found(stored=("qwen3.5:2b-q4_K_M",), wanted=BOTH))
    assert status.state == "ready"
    assert status.line == "Brain ready (CPU only: qwen3.5:4b isn't pulled)"


def test_only_the_gpu_model_pulled_is_ready_and_says_whats_missing():
    status = assess("auto", found(stored=("qwen3.5:4b",), wanted=BOTH))
    assert status.state == "ready" and "qwen3.5:2b-q4_K_M isn't pulled" in status.why


def test_neither_pulled_is_offline():
    assert assess("auto", found(stored=(), wanted=BOTH)).state == "offline"


@pytest.mark.parametrize("device, stored, state", [
    ("cpu", ("qwen3.5:4b",), "offline"),  # forced to the CPU model, which isn't there
    ("cpu", ("qwen3.5:2b-q4_K_M",), "ready"),
    ("gpu", ("qwen3.5:2b-q4_K_M",), "offline"),
    ("gpu", ("qwen3.5:4b",), "ready"),
])
def test_a_forced_device_needs_its_own_model(tmp_path, device, stored, state):
    for model in stored:
        put_model(tmp_path, model, config=QWEN35, layers=[("model", b"gguf")])
    lib = tmp_path / "lib" / "ollama"
    (lib / "cuda_v13").mkdir(parents=True)
    (lib / "llama-server.exe").write_bytes(b"")
    llm = Llm(gpu_model="qwen3.5:4b", cpu_model="qwen3.5:2b-q4_K_M", device=device)
    assert assess("auto", on_disk(llm, lib=lib, root=tmp_path, vram=lambda: 6.0)).state == state
