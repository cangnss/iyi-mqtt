# iyi-mqtt

An MQTT client for [iyi](https://iyi.dev), for versions 3.1.1 and 5.0: send measurements to a broker, and receive them. No dependencies beyond iyi's standard library.

[Türkçe](README.tr.md)

> **Experimental.** Tested against a broker of its own tests, against Mosquitto and against the Paho client. Not yet used in production. iyi itself is young and changes; this was written for iyi 0.22.0.

## First steps

MQTT needs a broker, the program all clients connect to. For trying, [Mosquitto](https://mosquitto.org) on your own computer: `brew install mosquitto`, then `mosquitto`.

In your project's folder, the one with `iyi.mod` in it (`iyi init` makes one):

```sh
iyi get github.com/cangnss/iyi-mqtt
```

```crystal
module app

import github.com/cangnss/iyi-mqtt/client::{MqttClient}
import github.com/cangnss/iyi-mqtt/packets::{MqttError}

problem = MqttClient.open("127.0.0.1") do |client|
  client.subscribe("plant/+/temperature", qos: 1).or_panic
  client.publish("plant/1/temperature", "23.5", qos: 1).or_panic
  client.each do |message|
    puts "#{message.topic}: #{message.text}"
    break
  end
end
puts problem.message if problem.is_a?(MqttError)
```

It prints `plant/1/temperature: 23.5`. `open` connects, runs the block, says goodbye and closes. Without the `break` it goes on taking messages until it is stopped.

## Topics

A topic is levels between slashes, such as `plant/1/temperature`. A subscription may leave some open:

| Filter | Takes |
|---|---|
| `plant/1/temperature` | only this one |
| `plant/+/temperature` | the temperature of every machine; `+` is one level |
| `plant/#` | everything of the plant; `#` stands at the end |

## How sure a message is to arrive

| QoS | What `publish` does | The message arrives |
|---|---|---|
| 0 | sends it and goes on | once, or not at all when the connection is lost |
| 1 | waits until the broker has it, and sends it again if need be | at least once |
| 2 | the same, with one step more | exactly once |

This is between a client and its broker. A receiver gets the lower of what was sent and what it subscribed with.

Measurements that come every second are fine with 0. For counts, alarms and orders use 1, and 2 where a double would do harm.

With `retain: true` the broker keeps the last message of a topic and gives it to everybody who subscribes later: good for states such as "running".

## Lost connections

Once `open` has connected, a lost connection is made again by itself, after a second at first and at most every 30 seconds. The subscriptions come back with it, and what was sent with QoS 1 or 2 and not confirmed goes out again. Meanwhile:

- `publish` with QoS 1 or 2 waits, up to `timeout_ms` (10 seconds unless told otherwise),
- `publish` with QoS 0 answers an error,
- `receive` and `each` wait on.

```crystal
def watch(client : MqttClient) : Nil
  client.on_change = ->(why : MqttError?) { puts(why.nil? ? "connected again" : why.message); nil }
end
```

What others send while this client is away is lost to it, unless the broker keeps its session. For that it needs a name of its own that never changes:

```crystal
def patient : Nil | MqttError | Cancelled
  MqttClient.open("127.0.0.1", client_id: "line-3-display", clean_session: false) do |client|
    client.subscribe("alarms/#", qos: 1).or_panic
  end
end
```

Two clients must not have the same `client_id`: the broker throws one out each time the other connects.

## Messages that must not be lost

`publish` waits for the broker, so a program cannot go on while there is no connection. `queue` hands the message over and answers at once. The client sends it when it can, in order, and again until the broker has it:

```crystal
import github.com/cangnss/iyi-mqtt/outbox::{MqttOutbox}

def count_pieces : Nil | MqttError | Cancelled
  outbox = MqttOutbox.new("pieces.outbox")
  MqttClient.open("127.0.0.1", outbox: outbox, start_offline: true) do |client|
    3.times { |i| client.queue("line3/pieces", i.to_s).or_panic }
  end
end
```

With a file name, a message is on the disk before `queue` answers, and goes out after a crash, a power cut or a restart. Without one it is kept in memory only. `start_offline: true` starts the program whether the broker can be reached or not.

After a restart a message that was on its way may arrive twice, even with QoS 2. Put a number or a time in it if that matters. One program at a time may use a file.

### Receiving without losing any

By itself the client confirms a message as soon as it has come. If the program ends before it has done something with it, the message is gone: the broker has let go of it. With `manual_ack: true` the program confirms each message when it is through with it:

```crystal
import std/file::{File}
import std/text

def write_down(path : String) : Nil | MqttError | Cancelled
  MqttClient.open("127.0.0.1", client_id: "recorder", clean_session: false, manual_ack: true) do |client|
    client.subscribe("line3/pieces", qos: 1).or_panic
    File.open(path, "a") do |file|
      client.each do |message|
        file.puts message.text
        file.flush
        client.ack(message)
      end
    end
  end
end
```

- It needs QoS 1 or 2, and for the broker to keep the messages, a `client_id` of its own and `clean_session: false`.
- What was not confirmed when the program ended comes again. So a message may come twice, even with QoS 2: when the program ended between writing it down and confirming it. If the broker went away as well, that can be all that were on their way.
- Confirm every message, also one you cannot use. The broker sends only so many at once (Mosquitto 20) and then waits; one that is never confirmed ends up stopping the rest.
- Any task may confirm, in any order. The broker hears of them in the order they came.

## Errors

Nothing raises when the network or the broker misbehaves. Every method answers its value or an `MqttError`, whose `kind` is:

| `kind` | What happened |
|---|---|
| `Connection` | no connection, or it was lost |
| `Timeout` | the broker did not answer in time. After a `publish` nobody knows whether it has the message |
| `Refused` | the broker said no: wrong password, or a topic that is not allowed |
| `Protocol` | what answered does not speak MQTT |
| `Invalid` | the call cannot be, such as publishing to `a/+`; nothing was sent |
| `Full` | the outbox holds as much as it may, 100 000 messages unless told otherwise |
| `Storage` | the outbox's file could not be written |

`.or_panic` ends the program on an error. In a program that is to stay up, look at the answer instead:

```crystal
def report(client : MqttClient, value : Float64) : Nil
  sent = client.publish("plant/1/temperature", value.to_s, qos: 1)
  puts sent.message if sent.is_a?(MqttError)
end
```

## Password, TLS and a last word

```crystal
import std/slice::{Bytes}
import github.com/cangnss/iyi-mqtt/packets::{Message}
import github.com/cangnss/iyi-mqtt/tls::{TlsDialer}

def secured(password : String) : Nil | MqttError | Cancelled
  # What the broker is to send when this client vanishes without a goodbye.
  will = Message.new("plant/1/state", Bytes.new(0), 1, true)
  client = MqttClient.new(TlsDialer.new("broker.example"), username: "line3", password: password, will: will)
  client.run do |open|
    open.publish("plant/1/state", "running", qos: 1, retain: true).or_panic
  end
end
```

The broker's certificate is always checked. `tls.iyi` says how to trust your own issuer and present a client certificate.

**Without TLS the password and every message travel readable.** Use it wherever the way leaves a network you trust.

A payload is whatever its sender wrote: check it before you use it, and before you print it on a terminal or put it on a page. While your program is busy, at most 1000 messages or 64 MB wait in memory (`max_waiting`, `max_waiting_bytes` of `MqttClient.new`), and the rest at the broker. After `on_change` said that the connection is there again, it is called once more for each subscription the broker does not take any more.

## Through a WebSocket

For networks that let only the web through:

```crystal
import github.com/cangnss/iyi-mqtt/stream::{TcpDialer}
import github.com/cangnss/iyi-mqtt/web::{WebDialer}

def through_the_web : MqttClient
  MqttClient.new(WebDialer.new(TcpDialer.new("broker.example", 8080), "/mqtt"))
end
```

With a `TlsDialer` inside it is encrypted. The path is the broker's choice; `/mqtt` is usual.

## MQTT 5.0

```crystal
import github.com/cangnss/iyi-mqtt/packets::{Version}
import github.com/cangnss/iyi-mqtt/props::{Properties}

def five : Nil | MqttError | Cancelled
  MqttClient.open("127.0.0.1", version: Version::V5) do |client|
    about = Properties.new(content_type: "text/plain", expiry: 60_i64, user: [{"unit", "°C"}])
    client.publish("plant/1/temperature", "23.5", qos: 1, properties: about).or_panic
  end
end
```

What 5.0 brings here:

- the broker says why it refuses, such as "not authorized" or "over quota",
- messages carry properties: what they are, when they expire, where an answer goes, and names and values of your own,
- the client keeps to the limits the broker names: messages at once, size, QoS,
- `subscribe` can leave out what this client sends itself (`no_local`) and what the broker kept (`no_retained`).

Use 3.1.1, the default, unless you need one of these. Brokers speak both.

## With iyi-modbus

Read a device with [iyi-modbus](https://github.com/cangnss/iyi-modbus) and pass it on:

```crystal
import github.com/cangnss/iyi-modbus/client::{ModbusClient}

def bridge(device : ModbusClient) : Nil | MqttError | Cancelled
  MqttClient.open("127.0.0.1") do |broker|
    loop do
      values = device.read_input_registers(1, 1)
      broker.publish("plant/1/temperature", (values[0].to_i32 / 10.0).to_s) if values.is_a?(Array(UInt16))
      break if sleep(1000).is_a?(Cancelled)
    end
  end
end
```

## The command line

From a clone of this repository:

```sh
iyi run mqtt.iyi -- sub 'plant/#' --host 127.0.0.1
iyi run mqtt.iyi -- pub plant/1/temperature 23.5 --qos 1 --host 127.0.0.1
```

The password for `--user` is read from `MQTT_PASSWORD`. `--help` lists the rest.

## What it does not do yet

- Of MQTT 5.0: topic aliases, subscription identifiers, and logging in by several steps (AUTH).
- Several filters in one request; call `subscribe` for each.

Unless you ask for [`manual_ack`](#receiving-without-losing-any), a message is confirmed to the broker once it is in this program's memory, and those the program had not dealt with when it ended are lost.

## Tests

```sh
iyi test test/                                          # the standards' bytes, and brokers that misbehave
pip install paho-mqtt && python3 interop/check.py       # Mosquitto and Paho; needs mosquitto and openssl
```

The second one switches Mosquitto off and on while 400 numbers go through at QoS 2, and checks that each arrives once and in order. It also kills a program that queues messages six times without warning, and checks that none is lost, and does the same to a program that takes 5000 messages and confirms them itself.

## Compared with other clients

| | iyi-mqtt | Paho for Go | Paho for Python |
|---|---|---|---|
| MQTT 3.1.1, QoS 0, 1 and 2 | yes | yes | yes |
| MQTT 5.0 | yes, but for [three parts](#what-it-does-not-do-yet) | in a package of its own, `paho.golang` | yes |
| TLS, passwords, a last word | yes | yes | yes |
| WebSocket | yes | yes | yes |
| Connects again by itself | yes | yes | yes |
| Keeps unconfirmed messages on disk | yes, those of `queue` | yes | no, in memory only |
| Lets the program confirm what it received | yes, `manual_ack` | yes | yes |
| Used in real projects | not yet | for years | for years |

As of 29 December 2026. Corrections are welcome.

## Speed

Messages of 100 bytes a second, with Mosquitto on the same 2-core Linux machine, the middle of five runs (three for Python):

| | iyi-mqtt | Paho for Go | Paho for Python |
|---|---|---|---|
| QoS 1, one at a time | 19 500 | 15 700 | 5 400 |
| QoS 1, fifty at a time | 151 000 | 48 000 | 10 100 |
| QoS 0, sent and received | 200 300 | 111 500 | 17 800 |
| Memory | 14 MB | 14 MB | 116 MB |

*One at a time* waits for the broker's answer before the next message. *Fifty at a time* has fifty tasks do that side by side. *Sent and received* counts messages that have also arrived at a second client.

Messages of QoS 1 waiting at the broker were received at 85 000 a second, and at 75 000 when the program confirms each itself (30 December 2026).

Over MQTT 5.0 iyi-mqtt was about as fast. Messages queued through a file went at 6 200 a second there; on a slow disk it is far less.

Do not choose a library by this: a plant seldom sends more than some hundred messages a second, which all three carry with ease, and the others have been in use for years. Measured on 29 December 2026 with iyi 0.22.0, Mosquitto 2.0.18, paho.mqtt.golang 1.5.0 and paho-mqtt 2.2.0; `bench/speed.iyi` is this package's side.

## License

[Apache 2.0](LICENSE)
