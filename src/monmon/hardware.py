"""Read local chip and core names once. CPU IDs need not follow perflevel order."""

from __future__ import annotations

import plistlib
import subprocess
from dataclasses import dataclass, field
from xml.parsers.expat import ExpatError

import psutil

from .power import ClusterSample, CoreSample, PowerSample


@dataclass
class Hardware:
    name: str = "Mac"
    model: str = ""
    # Logical CPU ID -> (cluster ID, core type), as reported by the device tree.
    cores: dict[int, tuple[int, str]] = field(default_factory=dict)

    @classmethod
    def detect(cls) -> Hardware:
        hardware = cls()
        try:
            info = subprocess.check_output(
                ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string", "hw.model", "hw.perflevel0.name"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            hardware.name, hardware.model, fastest = info.splitlines()
            tree = subprocess.check_output(
                ["/usr/sbin/ioreg", "-p", "IODeviceTree", "-n", "cpus", "-r", "-d", "2", "-al"],
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            # On the M5 Max the kernel calls its two classes M and P, while
            # sysctl names them Performance and Super, respectively.
            kinds = {"M": "P", "P": "S"} if fastest == "Super" else {}
            for cpu in plistlib.loads(tree)[0]["IORegistryEntryChildren"]:
                kind = cpu["cluster-type"].rstrip(b"\0").decode("ascii")
                hardware.cores[cpu["logical-cpu-id"]] = (cpu["logical-cluster-id"], kinds.get(kind, kind))
        except (
            OSError,
            subprocess.SubprocessError,
            LookupError,
            TypeError,
            ValueError,
            AttributeError,
            plistlib.InvalidFileException,
            ExpatError,
        ):
            hardware.cores.clear()  # Older systems and VMs may not expose the topology.
        return hardware

    def cpu_sample(self) -> PowerSample:
        """Load from scheduler time, without claiming frequency or power readings."""
        groups: dict[tuple[int, str], list[CoreSample]] = {}
        for cpu, percent in enumerate(psutil.cpu_percent(percpu=True)):
            key = self.cores.get(cpu, (0, "?"))
            groups.setdefault(key, []).append(CoreSample(cpu, None, percent / 100))
        clusters = [
            ClusterSample(f"Cluster {index}", kind, None, sum(c.active for c in cores) / len(cores), cores)
            for (index, kind), cores in groups.items()
        ]
        return PowerSample(0, clusters, None, None, None, None, None, None, self.model)
