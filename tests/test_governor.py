"""The resource governor (SPEC §15): GPU or CPU model from free VRAM, one Nova model at a time, unload on exit."""

from nova.config import Llm
from nova.governor import ALL_LAYERS, Choice, Governor, decide

GB = 1024**3
LLM = Llm(gpu_model="big:4b", cpu_model="small:2b", device="auto", headroom_gb=1.0)


def test_room_on_the_gpu_runs_the_gpu_model():
    assert decide(LLM, free_gb=6.0, need_gb=3.5) == Choice("big:4b", "gpu", "6.0 GB free ≥ 4.5 GB")


def test_tight_vram_runs_the_cpu_model():
    choice = decide(LLM, free_gb=3.0, need_gb=3.5)
    assert choice.model == "small:2b" and choice.device == "cpu" and choice.options == {"num_gpu": 0}
    assert "3.0 GB free" in choice.why


def test_no_nvidia_means_cpu():
    assert decide(LLM, free_gb=None, need_gb=3.5).device == "cpu"


def test_model_already_on_the_gpu_keeps_running_there():
    assert decide(LLM, free_gb=0.5, need_gb=3.5, resident=True).device == "gpu"


def test_device_setting_wins():
    assert decide(Llm(gpu_model="big:4b", cpu_model="small:2b", device="cpu"), free_gb=7.0, need_gb=1.0).device == "cpu"
    forced = decide(Llm(gpu_model="big:4b", cpu_model="small:2b", device="gpu"), free_gb=0.1, need_gb=3.5)
    assert forced.device == "gpu" and forced.model == "big:4b" and forced.options == {"num_gpu": ALL_LAYERS}


def test_simulated_low_vram():
    llm = Llm(gpu_model="big:4b", cpu_model="small:2b", simulate_free_vram_gb=0.5)
    assert decide(llm, free_gb=7.5, need_gb=3.5).device == "cpu"


class FakeClient:
    def __init__(self, loaded=(), sizes=None):
        self.unloaded = []
        self._loaded = list(loaded)
        self._sizes = sizes or {"big:4b": int(3.3 * GB), "small:2b": int(1.9 * GB)}

    def loaded(self, timeout=2.0):
        from nova.brain.llm import Loaded

        return tuple(Loaded(name, size, vram) for name, size, vram in self._loaded)

    def models(self, timeout=3.0):
        return dict(self._sizes)

    def unload(self, model, timeout=10.0):
        self.unloaded.append(model)
        self._loaded = [row for row in self._loaded if row[0] != model]


def governor(free=6.0, client=None, llm=LLM, clock=None):
    times = iter(clock or [0.0] * 100)
    return Governor(client or FakeClient(), lambda: llm, vram=lambda: free, clock=lambda: next(times))


def test_switching_models_unloads_the_last_one():
    client = FakeClient()
    free = [6.0]
    g = Governor(client, lambda: LLM, vram=lambda: free[0], clock=lambda: 0.0)
    assert g.choose().device == "gpu"
    free[0] = 0.5  # Fusion took the GPU
    g.forget()
    assert g.choose().device == "cpu"
    assert client.unloaded == ["big:4b"]


def test_simulated_low_vram_beats_a_resident_gpu_model():
    llm = Llm(gpu_model="big:4b", cpu_model="small:2b", simulate_free_vram_gb=0.5)
    assert decide(llm, free_gb=7.5, need_gb=3.5, resident=True).device == "cpu"


def test_need_comes_from_the_model_size_and_what_ollama_measured():
    client = FakeClient(loaded=[("big:4b", int(4.0 * GB), int(4.0 * GB))])
    g = governor(free=4.4, client=client)
    assert g.choose().why == "already on the GPU"
    assert g.need_gb("big:4b") == 4.0  # measured beats the estimate
    assert governor(client=FakeClient()).need_gb("big:4b") > 3.3  # file size + KV / buffers


def test_need_comes_from_the_store_without_asking_ollama():
    from nova.brain.llm import LLMError
    from nova.brain.store import Local

    asked = []

    class Down(FakeClient):
        def models(self, timeout=3.0):
            asked.append(1)
            raise LLMError("Ollama isn't answering")

    local = Local("big:4b", "m.gguf", None, int(2.5 * GB), "qwen35", "Q4_K_M")  # the model layer, no projector
    g = Governor(Down(), lambda: LLM, vram=lambda: 6.0, clock=lambda: 0.0,
                 resolve=lambda name: local if name == "big:4b" else None)
    assert g.need_gb("big:4b") == round(2.5 * 1.1 + 0.4, 2) and not asked
    assert g.need_gb("small:2b") == 4.0 and asked  # in neither: Ollama is asked, then a ~4B model is assumed


def test_a_recent_choice_is_reused_without_asking_again():
    calls = []
    client = FakeClient()
    g = Governor(client, lambda: LLM, vram=lambda: calls.append(1) or 6.0, clock=iter([0.0, 10.0, 20.0]).__next__)
    first = g.choose()
    g.used()
    assert g.choose() == first and len(calls) == 1


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def squeezed(free=0.5, loaded=True, idle_s=120.0):
    """A governor with the GPU model chosen and loaded, then ``idle_s`` of quiet and ``free`` GB left."""
    vram = [6.0]
    clock = Clock()
    client = FakeClient(loaded=[("big:4b", int(3.5 * GB), int(3.5 * GB))] if loaded else [])
    g = Governor(client, lambda: LLM, vram=lambda: vram[0], clock=clock)
    assert g.choose().device == "gpu"
    clock.now += idle_s
    vram[0] = free
    return g, client, vram, clock


def test_squeezed_vram_unloads_the_idle_gpu_model(caplog):
    g, client, vram, clock = squeezed(free=0.5)
    with caplog.at_level("INFO", logger="nova.governor"):
        assert g.squeeze()
    assert client.unloaded == ["big:4b"] and g.current is None
    assert "GPU needed elsewhere: unloaded" in caplog.text
    assert g.choose().device == "cpu"  # the next request picks afresh


def test_room_left_keeps_the_model():
    g, client, _vram, _clock = squeezed(free=1.5)  # headroom_gb 1.0
    assert not g.squeeze() and client.unloaded == [] and g.current is not None


def test_a_recent_request_keeps_the_model():
    g, client, _vram, clock = squeezed(free=0.5, idle_s=5.0)
    assert not g.squeeze() and client.unloaded == []
    g.used()
    clock.now += 30.0
    assert not g.squeeze()  # still under a minute since it was used


def test_nothing_to_squeeze_on_the_cpu_or_when_unloaded():
    g, client, _vram, _clock = squeezed(free=0.5, loaded=False)  # keep_alive already unloaded it
    assert not g.squeeze() and client.unloaded == []
    cpu = Governor(FakeClient(), lambda: LLM, vram=lambda: 0.5, clock=Clock())
    assert cpu.choose().device == "cpu" and not cpu.squeeze()
    assert not Governor(FakeClient(), lambda: LLM, vram=lambda: 0.5).squeeze()  # nothing chosen yet


def test_no_gpu_answer_keeps_the_model():
    g, client, vram, _clock = squeezed()
    vram[0] = None
    assert not g.squeeze() and client.unloaded == []


def test_close_unloads_novas_model():
    client = FakeClient()
    g = governor(client=client)
    g.choose()
    g.close()
    assert client.unloaded == ["big:4b"]


# --- a device whose model isn't pulled is never picked (fix F1b) ---------------------------------------------------


def stored_only(*names):
    from nova.brain.store import Local

    return lambda name: Local(name, "m.gguf", None, int(2.5 * GB), "qwen35", "Q4_K_M") if name in names else None


def test_the_gpu_model_not_pulled_means_the_cpu_model_even_with_room_on_the_gpu():
    g = Governor(FakeClient(), lambda: LLM, vram=lambda: 6.0, clock=lambda: 0.0, resolve=stored_only("small:2b"))
    choice = g.choose()
    assert (choice.model, choice.device) == ("small:2b", "cpu") and "big:4b isn't pulled" in choice.why


def test_the_cpu_model_not_pulled_means_the_gpu_model_on_the_cpu_when_the_gpu_is_full():
    g = Governor(FakeClient(), lambda: LLM, vram=lambda: 0.5, clock=lambda: 0.0, resolve=stored_only("big:4b"))
    choice = g.choose()
    assert (choice.model, choice.device) == ("big:4b", "cpu") and choice.options["num_gpu"] == 0
    assert "small:2b isn't pulled" in choice.why


def test_both_pulled_or_neither_leaves_the_choice_to_vram():
    for resolve in (stored_only("big:4b", "small:2b"), stored_only()):  # neither: Ollama may answer for both
        assert Governor(FakeClient(), lambda: LLM, vram=lambda: 6.0, clock=lambda: 0.0,
                        resolve=resolve).choose().model == "big:4b"
        assert Governor(FakeClient(), lambda: LLM, vram=lambda: 0.5, clock=lambda: 0.0,
                        resolve=resolve).choose().model == "small:2b"


def test_a_forced_device_is_left_alone():
    from dataclasses import replace

    llm = replace(LLM, device="gpu")
    g = Governor(FakeClient(), lambda: llm, vram=lambda: 6.0, clock=lambda: 0.0, resolve=stored_only("small:2b"))
    assert g.choose().model == "big:4b"  # what he asked for; the status says it can't run


# --- the VRAM watch moves the model (fix F1b) ----------------------------------------------------------------------


def test_squeeze_reads_simulated_vram():
    from dataclasses import replace

    llm = [LLM]
    clock = Clock()
    client = FakeClient(loaded=[("big:4b", int(3.5 * GB), int(3.5 * GB))])
    g = Governor(client, lambda: llm[0], vram=lambda: 6.0, clock=clock)
    assert g.choose().device == "gpu"
    clock.now += 120.0
    assert not g.squeeze()  # 6 GB really free
    llm[0] = replace(LLM, simulate_free_vram_gb=0.5)
    assert g.squeeze() and client.unloaded == ["big:4b"]


def on_cpu(free=6.0, resident=True, llm=LLM):
    """A governor whose last choice was the CPU model (VRAM was short), then ``free`` GB on the GPU."""
    vram = [0.5]
    client = FakeClient(loaded=[("small:2b", int(1.9 * GB), 0)] if resident else [])
    g = Governor(client, lambda: llm, vram=lambda: vram[0], clock=Clock())
    assert g.choose().device == ("cpu" if llm.device != "gpu" else "gpu")
    vram[0] = free
    return g


def test_room_on_the_gpu_while_the_cpu_model_runs():
    assert on_cpu(free=6.0).gpu_room()


def test_no_room_or_nothing_loaded_or_a_forced_device_means_stay():
    from dataclasses import replace

    assert not on_cpu(free=3.0).gpu_room()  # 3.3 GB need + 1 GB headroom
    assert not on_cpu(free=6.0, resident=False).gpu_room()  # the CPU model isn't loaded: nothing to move
    assert not on_cpu(free=6.0, llm=replace(LLM, device="cpu")).gpu_room()
    assert not on_cpu(free=6.0, llm=replace(LLM, simulate_free_vram_gb=0.5)).gpu_room()
    assert not governor(free=6.0).gpu_room()  # nothing chosen yet


def test_no_room_when_the_gpu_model_runs_already():
    g = governor(free=6.0)
    assert g.choose().device == "gpu" and not g.gpu_room()


def test_room_brings_the_gpu_model_back_when_it_ran_on_the_cpu_for_want_of_a_cpu_model():
    vram = [0.5]
    client = FakeClient(loaded=[("big:4b", int(2.5 * GB), 0)])  # the 4B on the CPU: the 2B isn't pulled
    g = Governor(client, lambda: LLM, vram=lambda: vram[0], clock=Clock(), resolve=stored_only("big:4b"))
    assert g.choose() == Choice("big:4b", "cpu", "small:2b isn't pulled")
    vram[0] = 6.0
    assert g.gpu_room()


def test_no_room_for_a_gpu_model_that_isnt_pulled():
    vram = [0.5]
    client = FakeClient(loaded=[("small:2b", int(1.9 * GB), 0)])
    g = Governor(client, lambda: LLM, vram=lambda: vram[0], clock=Clock(), resolve=stored_only("small:2b"))
    assert g.choose().model == "small:2b"
    vram[0] = 6.0
    assert not g.gpu_room()


def test_need_counts_the_vision_projector_only_with_vision_on():
    from nova.brain.store import Local

    local = Local("big:4b", "m.gguf", "p.gguf", int(2.5 * GB), "qwen35", "Q4_K_M", projector_size=int(0.6 * GB))
    on, off = (Governor(FakeClient(), lambda v=v: Llm(gpu_model="big:4b", cpu_model="small:2b", vision=v),
                        vram=lambda: 6.0, clock=lambda: 0.0, resolve=lambda name: local) for v in (True, False))
    assert round(on.need_gb("big:4b") - off.need_gb("big:4b"), 2) == round(0.6 * 1.35, 2)
