"""Docker image housekeeping: one old app image per repo is kept, week-old cache is purged."""

import subprocess


def test_old_app_images_are_pruned_and_old_cache_purged(monkeypatch):
    from varmistin import provisioner

    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        if "ls" in argv:
            return subprocess.CompletedProcess(
                argv, 0,
                "varmistin-app-demo:new\nvarmistin-app-demo:prev\nvarmistin-app-demo:old\n", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(provisioner, "_run", fake_run)
    provisioner._prune_old_images("demo", "varmistin-app-demo:new")

    assert calls[0] == ["docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}",
                        "varmistin-app-demo"]
    assert ["docker", "image", "rm", "varmistin-app-demo:old"] in calls
    assert ["docker", "builder", "prune", "--force", "--filter", "until=168h"] in calls


def test_nothing_to_prune_leaves_the_previous_image_alone(monkeypatch):
    from varmistin import provisioner

    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(
            argv, 0, "varmistin-app-demo:new\nvarmistin-app-demo:prev\n", "")

    monkeypatch.setattr(provisioner, "_run", fake_run)
    provisioner._prune_old_images("demo", "varmistin-app-demo:new")

    assert not [call for call in calls if "rm" in call]
