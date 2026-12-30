#!/usr/bin/env python3
"""Checks this package against software that is not its own: the Mosquitto
broker and the Paho client for Python.

    apt install mosquitto openssl && pip install paho-mqtt
    python3 interop/check.py

Everything runs on this computer, on free ports, and is gone afterwards."""

import os
import pathlib
import shutil
import socket
import subprocess
import tempfile
import threading
import time

import paho.mqtt.client as paho
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties

ROOT = pathlib.Path(__file__).resolve().parent.parent
BROKER = shutil.which("mosquitto") or "/usr/sbin/mosquitto"


def free_port():
    with socket.socket() as one:
        one.bind(("127.0.0.1", 0))
        return one.getsockname()[1]


class Broker:
    def __init__(self, folder, *lines):
        self.port = free_port()
        self.file = folder / f"{self.port}.conf"
        self.file.write_text("\n".join([f"listener {self.port} 127.0.0.1", "persistence true", f"persistence_location {folder}/",
                                        f"persistence_file {self.port}.db", "max_queued_messages 0", "user root", *lines]) + "\n")
        # Ubuntu 26.04 lets /usr/sbin/mosquitto read its settings from
        # /etc/mosquitto alone. The rule is for that path, so a copy of the
        # program may read those here.
        self.program = folder / "mosquitto"
        if not self.program.exists():
            shutil.copy(BROKER, self.program)
        self.log = folder / f"{self.port}.log"
        self.start()

    def start(self):
        with self.log.open("a") as log:
            self.process = subprocess.Popen([self.program, "-c", str(self.file)], stdout=log, stderr=log)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), 1).close()
                return
            except OSError:
                time.sleep(0.05)
        raise SystemExit(f"mosquitto did not start:\n{self.log.read_text()}")

    def stop(self):
        self.process.terminate()
        self.process.wait()


def build(source, to):
    subprocess.run(["iyi", "build", "-o", str(to), source], cwd=ROOT, check=True)
    return str(to)


def listener(port, topic, qos=2):
    """A Paho client that gathers what comes."""
    got, ready = [], threading.Event()
    client = paho.Client(paho.CallbackAPIVersion.VERSION2)
    client.on_connect = lambda c, *_: c.subscribe(topic, qos)
    client.on_subscribe = lambda *_: ready.set()
    client.on_message = lambda _c, _u, m: got.append((m.topic, m.payload.decode(), m.qos, m.retain))
    client.connect("127.0.0.1", port)
    client.loop_start()
    assert ready.wait(10)
    return client, got


def until(true, seconds=10):
    end = time.time() + seconds
    while not true():
        assert time.time() < end, "waited in vain"
        time.sleep(0.02)


def certificates(folder):
    def openssl(*words):
        subprocess.run(["openssl", *words], cwd=folder, check=True, capture_output=True)
    (folder / "ext").write_text("subjectAltName=DNS:localhost\nbasicConstraints=CA:FALSE\n")
    for name in ("ca", "other"):
        openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", f"{name}.key",
                "-out", f"{name}.pem", "-days", "2", "-subj", f"/CN={name}", "-addext", "keyUsage=critical,keyCertSign")
    openssl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", "server.key", "-out", "server.csr", "-subj", "/CN=localhost")
    openssl("x509", "-req", "-in", "server.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-days", "2", "-out", "server.pem", "-extfile", "ext")


with tempfile.TemporaryDirectory() as folder:
    folder = pathlib.Path(folder)
    worker = build("interop/worker.iyi", folder / "worker")
    tool = build("mqtt.iyi", folder / "mqtt")

    def mqtt(*words, **more):
        return subprocess.run([tool, *words], capture_output=True, text=True, timeout=30, **more)

    broker = Broker(folder, "allow_anonymous true")
    port = str(broker.port)
    for version in ("3", "5"):
        subprocess.run([worker, "round", port, version, "plain"], check=True, timeout=120)
    print("ok - messages of 0 to 900000 bytes go through Mosquitto and back, at every QoS, over 3.1.1 and 5.0")

    client, got = listener(broker.port, "from/iyi/#")
    for qos in "012":
        assert mqtt("pub", f"from/iyi/{qos}", f"sıcaklık {qos} €", "--qos", qos, "--port", port).returncode == 0
    until(lambda: len(got) == 3)
    assert sorted(got) == [(f"from/iyi/{q}", f"sıcaklık {q} €", q, False) for q in range(3)], got
    print("ok - Paho gets what this client publishes")

    assert mqtt("pub", "kept", "still here", "--retain", "--qos", "1", "--port", port).returncode == 0
    done = mqtt("sub", "kept", "--count", "1", "--port", port)
    assert done.stdout == "kept\tstill here\n", done
    watching = subprocess.Popen([tool, "sub", "from/paho", "--count", "3", "--qos", "2", "--port", port], stdout=subprocess.PIPE, text=True)
    time.sleep(1)
    for qos in range(3):
        client.publish("from/paho", f"n{qos}", qos).wait_for_publish(10)
    assert sorted(watching.communicate(timeout=20)[0].split()) == ["from/paho"] * 3 + ["n0", "n1", "n2"]
    print("ok - this client gets what Paho publishes, and what the broker kept")

    other, wills = listener(broker.port, "will")
    dying = subprocess.Popen([worker, "will", port], stdout=subprocess.PIPE, text=True)
    assert dying.stdout.readline() == "ready\n"
    dying.kill()
    until(lambda: wills)
    assert wills[0][:3] == ("will", "gone", 1), wills
    print("ok - the broker speaks for a client that died")
    for one in (client, other):
        one.loop_stop()
        one.disconnect()

    five = paho.Client(paho.CallbackAPIVersion.VERSION2, protocol=paho.MQTTv5)
    asked, ready = [], threading.Event()

    def reply(c, _u, m):
        asked.append(m)
        back = Properties(PacketTypes.PUBLISH)
        back.CorrelationData = m.properties.CorrelationData
        back.UserProperty = ("sure", "yes")
        c.publish(m.properties.ResponseTopic, "23.5", 1, properties=back)

    five.on_message = reply
    five.on_subscribe = lambda *_: ready.set()
    five.connect("127.0.0.1", broker.port)
    five.loop_start()
    five.subscribe("questions", 1)
    assert ready.wait(10)
    subprocess.run([worker, "ask", port], check=True, timeout=30)
    question = asked[0].properties
    assert (question.ContentType, question.PayloadFormatIndicator, question.UserProperty) == ("text/plain", 1, [("unit", "°C")]), question
    five.loop_stop()
    five.disconnect()
    print("ok - a question over MQTT 5 gets its answer from Paho, properties and all")

    hearing = subprocess.Popen([worker, "listen", port], stdout=subprocess.PIPE, text=True)
    time.sleep(1)
    counting = subprocess.Popen([worker, "numbers", port])
    for _ in range(3):
        time.sleep(0.7)
        broker.stop()
        time.sleep(0.4)
        broker.start()
    out = hearing.communicate(timeout=60)[0].split()
    assert counting.wait(30) == 0
    assert out == [str(i) for i in range(400)], (len(out), len(set(out)), out[:5], out[-5:])
    print("ok - 400 numbers at QoS 2 arrive once and in order while the broker is switched off and on three times")

    # Paho keeps count; this package's program is killed without warning again
    # and again, and the broker goes away as well.
    counter, counted = listener(broker.port, "queued", 1)
    box, said, at = str(folder / "outbox"), [], 0
    for turn in range(6):
        filling = subprocess.Popen([worker, "queue", port, box, str(at), "100000"], stdout=subprocess.PIPE, text=True)
        if turn % 2:
            time.sleep(0.2)
            broker.stop()
        end = time.time() + 0.6
        while time.time() < end:
            said.append(int(filling.stdout.readline()))
        filling.kill()
        rest = filling.stdout.read()
        said += [int(line) for line in rest.split("\n")[:-1]]
        filling.wait()
        # The one after the last it spoke of may be in the outbox too.
        at = said[-1] + 2
        if turn % 2:
            broker.start()
            until(counter.is_connected)
            time.sleep(0.3)
    subprocess.run([worker, "queue", port, box, "0", "0"], check=True, timeout=60)
    until(lambda: set(said) <= {int(one[1]) for one in counted}, 20)
    counter.loop_stop()
    counter.disconnect()
    print(f"ok - none of {len(said)} queued messages is lost while the program is killed six times and the broker three")

    # The other way round: a program that confirms what it has written down is
    # killed while thousands wait, and the broker goes away as well.
    for version in ("3", "5"):
        for qos in (1, 2):
            kept = folder / f"kept{version}{qos}"
            keep = [worker, "keep", port, str(kept), version, str(qos)]
            # The session begins, so that the broker keeps what comes later.
            subprocess.run(keep, check=True, timeout=30)
            filler = paho.Client(paho.CallbackAPIVersion.VERSION2)
            filler.max_queued_messages_set(0)
            filler.connect("127.0.0.1", broker.port)
            filler.loop_start()
            for sent in [filler.publish("backlog", str(i), qos=1) for i in range(5000)]:
                sent.wait_for_publish(20)
            filler.disconnect()
            for turn in range(6):
                keeping = subprocess.Popen(keep)
                time.sleep(0.05 + turn * 0.02)
                if turn % 3 == 2:
                    broker.stop()
                    broker.start()
                    time.sleep(0.2)
                keeping.kill()
                keeping.wait()
            at_kill = len(kept.read_text().split())
            subprocess.run(keep, check=True, timeout=60)
            numbers = [int(line) for line in kept.read_text().split()]
            assert set(numbers) == set(range(5000)), (version, qos, sorted(set(range(5000)) - set(numbers))[:5])
            twice = len(numbers) - 5000
            print(f"ok - MQTT {version}, QoS {qos}: none of 5000 messages is lost while the program that takes them is killed six times and the broker twice ({at_kill} taken by then, {twice} came twice)")
    broker.stop()

    ws = free_port()
    broker = Broker(folder, "allow_anonymous true", f"listener {ws} 127.0.0.1", "protocol websockets")
    for version in ("3", "5"):
        subprocess.run([worker, "round", str(ws), version, "web"], check=True, timeout=120)
    print("ok - the same through a WebSocket")
    broker.stop()

    passwords = folder / "passwords"
    subprocess.run([shutil.which("mosquitto_passwd"), "-b", "-c", str(passwords), "ali", "sır"], check=True, capture_output=True)
    broker = Broker(folder, "allow_anonymous false", f"password_file {passwords}")
    words = ("pub", "a", "x", "--qos", "1", "--port", str(broker.port))
    assert mqtt(*words, "--user", "ali", env={**os.environ, "MQTT_PASSWORD": "sır"}).returncode == 0
    for more, environment in ((("--user", "ali"), {"MQTT_PASSWORD": "wrong"}), ((), {})):
        done = mqtt(*words, *more, env={**os.environ, **environment})
        assert done.returncode == 1 and "refused the connection" in done.stderr, done
    print("ok - the right password gets in, and no other")
    broker.stop()

    certificates(folder)
    broker = Broker(folder, "allow_anonymous true", f"cafile {folder}/ca.pem", f"certfile {folder}/server.pem", f"keyfile {folder}/server.key")
    port = str(broker.port)
    subprocess.run([worker, "round", port, "5", "plain", str(folder / "ca.pem")], check=True, timeout=120)
    for host, ca in (("localhost", "other.pem"), ("127.0.0.1", "ca.pem")):
        done = mqtt("pub", "a", "x", "--tls", "--ca", str(folder / ca), "--host", host, "--port", port)
        assert done.returncode == 1, done
    broker.stop()
    print("ok - the same over TLS, and a certificate of another issuer or name is refused")

    mistakes = [["pub"], ["pub", "a"], ["sub"], ["fly"], ["pub", "a", "b", "--qos", "3"], ["pub", "a", "b", "--port", "0"], ["pub", "a", "b", "--ca", "x"],
                ["sub", "a", "--what"], ["sub", "a", "--count"], ["pub", "a", "b", "--tls", "--ca", "/nowhere"], ["pub", "a", "b", "--web", "mqtt"], ["pub", "a", "b", "--outbox", "x"], []]
    for words in mistakes:
        assert mqtt(*words).returncode == 2, words
    for words in (["pub", "a/#", "x"], ["pub", "a", "x"]):
        done = mqtt(*words, "--port", str(free_port()))
        assert done.returncode == 1 and done.stderr.startswith("mqtt: "), done
    print(f"ok - the command line refuses {len(mistakes)} mistakes and reports a missing broker")
