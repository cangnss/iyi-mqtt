# iyi-mqtt

An MQTT client for [iyi](https://iyi.dev): send measurements to a broker, and receive them. No dependencies beyond iyi's standard library.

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

## Errors

Nothing raises when the network or the broker misbehaves. Every method answers its value or an `MqttError`, whose `kind` is:

| `kind` | What happened |
|---|---|
| `Connection` | no connection, or it was lost |
| `Timeout` | the broker did not answer in time. After a `publish` nobody knows whether it has the message |
| `Refused` | the broker said no: wrong password, or a topic that is not allowed |
| `Protocol` | what answered does not speak MQTT 3.1.1 |
| `Invalid` | the call cannot be, such as publishing to `a/+`; nothing was sent |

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

- MQTT 5.0. Brokers speak 3.1.1 as well.
- MQTT over WebSocket.
- Keep unsent messages over a restart of the program. They are in memory only.
- Several filters in one request; call `subscribe` for each.

A message is confirmed to the broker once it is in this program's memory. One that was not taken with `receive` when the program ends is lost.

## Tests

```sh
iyi test test/                                          # the standard's bytes, and a broker that misbehaves
pip install paho-mqtt && python3 interop/check.py       # Mosquitto and Paho; needs mosquitto and openssl
```

The second one switches Mosquitto off and on three times while 400 numbers go through at QoS 2, and checks that each arrives once and in order.

## License

[Apache 2.0](LICENSE)
