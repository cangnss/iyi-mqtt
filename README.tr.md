# iyi-mqtt

[iyi](https://iyi.dev) dili için MQTT istemcisi: ölçümleri bir broker'a gönderir ve oradan alır. iyi'nin standart kütüphanesinden başka bağımlılığı yok.

[English](README.md)

> **Deneysel.** Kendi testlerindeki broker'a, Mosquitto'ya ve Paho istemcisine karşı test edildi. Henüz üretimde kullanılmadı. iyi genç bir dil ve değişiyor; bu paket iyi 0.22.0 için yazıldı.

## İlk adımlar

MQTT için bir broker gerekir; bütün istemciler ona bağlanır. Denemek için kendi bilgisayarında [Mosquitto](https://mosquitto.org) yeterli: `brew install mosquitto`, sonra `mosquitto`.

Projenin klasöründe, yani `iyi.mod` dosyasının olduğu yerde (`iyi init` oluşturur):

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

Ekrana `plant/1/temperature: 23.5` yazar. `open` bağlanır, bloğu çalıştırır, broker'a veda edip kapatır. `break` olmazsa durdurulana kadar mesaj almaya devam eder.

## Konular (topic)

Konu, eğik çizgiyle ayrılan seviyelerden oluşur: `plant/1/temperature`. Abonelikte bazı seviyeler açık bırakılabilir:

| Filtre | Ne alır? |
|---|---|
| `plant/1/temperature` | yalnızca bunu |
| `plant/+/temperature` | her makinenin sıcaklığını; `+` tek seviyedir |
| `plant/#` | tesisteki her şeyi; `#` en sonda durur |

## Mesajın ulaşma güvencesi

| QoS | `publish` ne yapar? | Mesaj |
|---|---|---|
| 0 | gönderir ve devam eder | bir kez ulaşır, bağlantı koparsa hiç ulaşmaz |
| 1 | broker alana kadar bekler, gerekirse yeniden gönderir | en az bir kez ulaşır |
| 2 | aynısı, bir adım fazlasıyla | tam bir kez ulaşır |

Bu güvence istemci ile broker arasındadır. Alıcı, gönderilenle abone olunan QoS'un düşük olanını alır.

Her saniye gelen ölçümler için 0 yeterli. Sayaç, alarm ve iş emri için 1, iki kez gelmesi zarar verecekse 2 kullan.

`retain: true` ile broker konunun son mesajını saklar ve sonradan abone olan herkese verir. "Çalışıyor" gibi durum bilgileri için uygundur.

## Bağlantı koparsa

`open` bir kez bağlandıktan sonra kopan bağlantı kendiliğinden yeniden kurulur: önce bir saniye sonra, en seyrek 30 saniyede bir denenir. Abonelikler geri gelir, QoS 1 veya 2 ile gönderilip onaylanmamış mesajlar yeniden gider. Bu sırada:

- QoS 1 veya 2 ile `publish`, `timeout_ms` kadar bekler (belirtmezsen 10 saniye),
- QoS 0 ile `publish` hata döndürür,
- `receive` ve `each` beklemeyi sürdürür.

```crystal
def watch(client : MqttClient) : Nil
  client.on_change = ->(why : MqttError?) { puts(why.nil? ? "yeniden bağlandı" : why.message); nil }
end
```

İstemci yokken gönderilen mesajları broker saklamazsa kaçırırsın. Saklaması için değişmeyen bir ad gerekir:

```crystal
def patient : Nil | MqttError | Cancelled
  MqttClient.open("127.0.0.1", client_id: "line-3-display", clean_session: false) do |client|
    client.subscribe("alarms/#", qos: 1).or_panic
  end
end
```

İki istemcinin `client_id` değeri aynı olmamalı: biri bağlandıkça broker diğerini atar.

## Hatalar

Ağ veya broker bozulduğunda program durmaz. Her metot ya değeri ya da bir `MqttError` döndürür:

| `kind` | Ne oldu? |
|---|---|
| `Connection` | bağlantı yok veya koptu |
| `Timeout` | broker zamanında cevap vermedi. `publish` sonrasında mesajı alıp almadığı bilinmez |
| `Refused` | broker reddetti: parola yanlış veya konuya izin yok |
| `Protocol` | karşıdaki MQTT 3.1.1 konuşmuyor |
| `Invalid` | böyle bir çağrı olamaz, örneğin `a/+` konusuna yayın; hiçbir şey gönderilmedi |

`.or_panic` hata olunca programı bitirir. Açık kalması gereken bir programda bunun yerine cevaba bak:

```crystal
def report(client : MqttClient, value : Float64) : Nil
  sent = client.publish("plant/1/temperature", value.to_s, qos: 1)
  puts sent.message if sent.is_a?(MqttError)
end
```

## Parola, TLS ve son söz

```crystal
import std/slice::{Bytes}
import github.com/cangnss/iyi-mqtt/packets::{Message}
import github.com/cangnss/iyi-mqtt/tls::{TlsDialer}

def secured(password : String) : Nil | MqttError | Cancelled
  # İstemci veda etmeden kaybolursa broker'ın göndereceği mesaj.
  will = Message.new("plant/1/state", Bytes.new(0), 1, true)
  client = MqttClient.new(TlsDialer.new("broker.example"), username: "line3", password: password, will: will)
  client.run do |open|
    open.publish("plant/1/state", "running", qos: 1, retain: true).or_panic
  end
end
```

Broker'ın sertifikası her zaman denetlenir. Kendi sertifikanı nasıl kullanacağını `tls.iyi` anlatır.

**TLS olmadan parola da mesajlar da okunabilir gider.** Güvendiğin ağın dışına çıkan her yerde TLS kullan.

## iyi-modbus ile birlikte

Cihazı [iyi-modbus](https://github.com/cangnss/iyi-modbus) ile oku, değeri broker'a aktar:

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

## Komut satırı

Bu deponun bir kopyasında:

```sh
iyi run mqtt.iyi -- sub 'plant/#' --host 127.0.0.1
iyi run mqtt.iyi -- pub plant/1/temperature 23.5 --qos 1 --host 127.0.0.1
```

`--user` için parola `MQTT_PASSWORD` değişkeninden okunur. Kalan seçenekler `--help` ile.

## Henüz yapamadıkları

- MQTT 5.0. Broker'lar 3.1.1'i de konuşur.
- WebSocket üzerinden MQTT.
- Gönderilmemiş mesajları program yeniden başlayınca hatırlamak. Yalnızca bellekte dururlar.
- Tek istekte birden çok filtre; her biri için `subscribe` çağır.

Bir mesaj programın belleğine girince broker'a onaylanır. Program bittiğinde `receive` ile alınmamış olanlar kaybolur.

## Testler

```sh
iyi test test/                                          # standarttaki baytlar ve bozuk davranan bir broker
pip install paho-mqtt && python3 interop/check.py       # Mosquitto ve Paho; mosquitto ve openssl gerekir
```

İkincisi, QoS 2 ile 400 sayı giderken Mosquitto'yu üç kez kapatıp açar ve her birinin sırayla, tam bir kez ulaştığını denetler.

## Lisans

[Apache 2.0](LICENSE)
