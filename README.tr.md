# iyi-mqtt

[iyi](https://iyi.dev) dili için MQTT istemcisi, 3.1.1 ve 5.0 sürümleri: ölçümleri bir broker'a gönderir ve oradan alır. iyi'nin standart kütüphanesinden başka bağımlılığı yok.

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

## Kaybolmaması gereken mesajlar

`publish` broker'ı bekler, yani bağlantı yokken program ilerleyemez. `queue` mesajı teslim alır ve hemen döner. İstemci onu ilk fırsatta, sırasıyla gönderir ve broker alana kadar yeniden dener:

```crystal
import github.com/cangnss/iyi-mqtt/outbox::{MqttOutbox}

def count_pieces : Nil | MqttError | Cancelled
  outbox = MqttOutbox.new("pieces.outbox")
  MqttClient.open("127.0.0.1", outbox: outbox, start_offline: true) do |client|
    3.times { |i| client.queue("line3/pieces", i.to_s).or_panic }
  end
end
```

Dosya adı verirsen mesaj, `queue` dönmeden önce diske yazılır; program çökse, elektrik kesilse veya yeniden başlasa da sonra gider. Vermezsen yalnızca bellekte durur. `start_offline: true` programı broker'a ulaşılsa da ulaşılmasa da başlatır.

Yeniden başlatmadan sonra, o sırada yolda olan bir mesaj QoS 2 ile bile iki kez ulaşabilir. Önemliyse mesaja bir numara veya saat koy. Bir dosyayı aynı anda tek program kullanabilir.

### Gelen mesajı kaybetmeden almak

İstemci normalde mesaj gelir gelmez onaylar. Program onunla işini bitirmeden kapanırsa mesaj kaybolur, çünkü broker onu silmiştir. `manual_ack: true` ile her mesajı, işi bitince program onaylar:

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

- QoS 1 veya 2 gerekir. Broker'ın mesajları saklaması için de değişmeyen bir `client_id` ve `clean_session: false` gerekir.
- Program kapandığında onaylanmamış olanlar yeniden gelir. Bu yüzden bir mesaj QoS 2 ile bile iki kez gelebilir: program onu kaydettikten sonra, onaylamadan kapandıysa. O sırada broker da gittiyse, yolda olanların hepsi yeniden gelebilir.
- Her mesajı onayla, işine yaramayanı da. Broker aynı anda belli sayıda mesaj gönderir (Mosquitto 20) ve bekler; hiç onaylanmayan bir mesaj sonunda gerisini durdurur.
- Herhangi bir görev, herhangi bir sırayla onaylayabilir. Broker onayları geliş sırasıyla alır.

## Hatalar

Ağ veya broker bozulduğunda program durmaz. Her metot ya değeri ya da bir `MqttError` döndürür:

| `kind` | Ne oldu? |
|---|---|
| `Connection` | bağlantı yok veya koptu |
| `Timeout` | broker zamanında cevap vermedi. `publish` sonrasında mesajı alıp almadığı bilinmez |
| `Refused` | broker reddetti: parola yanlış veya konuya izin yok |
| `Protocol` | karşıdaki MQTT konuşmuyor |
| `Invalid` | böyle bir çağrı olamaz, örneğin `a/+` konusuna yayın; hiçbir şey gönderilmedi |
| `Full` | kuyruk dolu; belirtmezsen sınır 100.000 mesaj |
| `Storage` | kuyruğun dosyasına yazılamadı |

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

Mesajın içeriği, gönderen ne yazdıysa odur: kullanmadan, terminale basmadan ya da bir sayfaya koymadan önce denetle. Programın meşgulken bellekte en çok 1000 mesaj ya da 64 MB bekler (`MqttClient.new` içindeki `max_waiting` ve `max_waiting_bytes`), gerisi broker'da durur. `on_change` yeniden bağlandığını söyledikten sonra, broker'ın artık kabul etmediği her abonelik için bir kez daha çağrılır.

## WebSocket üzerinden

Yalnızca web trafiğine izin veren ağlar için:

```crystal
import github.com/cangnss/iyi-mqtt/stream::{TcpDialer}
import github.com/cangnss/iyi-mqtt/web::{WebDialer}

def through_the_web : MqttClient
  MqttClient.new(WebDialer.new(TcpDialer.new("broker.example", 8080), "/mqtt"))
end
```

İçine `TlsDialer` koyarsan şifreli olur. Yolu broker belirler, alışılmışı `/mqtt`'dir.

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

5.0 ile gelenler:

- broker neden reddettiğini söyler: "not authorized", "over quota" gibi,
- mesajlar özellik taşır: türü, ne zaman geçersiz olacağı, cevabın nereye gideceği ve senin belirlediğin adlar ile değerler,
- istemci broker'ın söylediği sınırlara uyar: aynı anda giden mesaj sayısı, boyut, QoS,
- `subscribe`, istemcinin kendi gönderdiklerini (`no_local`) ve broker'ın sakladıklarını (`no_retained`) dışarıda bırakabilir.

Bunlardan birine ihtiyacın yoksa varsayılan 3.1.1'i kullan. Broker'lar ikisini de konuşur.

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

- MQTT 5.0'dan: konu takma adları (topic alias), abonelik numaraları ve çok adımlı giriş (AUTH).
- Tek istekte birden çok filtre; her biri için `subscribe` çağır.

[`manual_ack`](#gelen-mesajı-kaybetmeden-almak) istemezsen bir mesaj programın belleğine girince broker'a onaylanır; program kapandığında işi bitmemiş olanlar kaybolur.

## Testler

```sh
iyi test test/                                          # standarttaki baytlar ve bozuk davranan bir broker
pip install paho-mqtt && python3 interop/check.py       # Mosquitto ve Paho; mosquitto ve openssl gerekir
```

İkincisi, QoS 2 ile 400 sayı giderken Mosquitto'yu kapatıp açar ve her birinin sırayla, tam bir kez ulaştığını denetler. Ayrıca kuyruğa mesaj yazan bir programı altı kez aniden öldürür ve hiçbir mesajın kaybolmadığını denetler. Aynısını, 5000 mesajı alıp kendisi onaylayan bir programa da yapar.

## Diğer istemcilerle karşılaştırma

| | iyi-mqtt | Paho (Go) | Paho (Python) |
|---|---|---|---|
| MQTT 3.1.1, QoS 0, 1 ve 2 | var | var | var |
| MQTT 5.0 | var, [üç parçası](#henüz-yapamadıkları) eksik | ayrı bir pakette, `paho.golang` | var |
| TLS, parola, son söz | var | var | var |
| WebSocket | var | var | var |
| Kendiliğinden yeniden bağlanma | var | var | var |
| Onaylanmamış mesajı diskte saklama | var, `queue` ile gidenler | var | yok, yalnızca bellekte |
| Gelen mesajı programın onaylaması | var, `manual_ack` | var | var |
| Gerçek projelerde kullanım | henüz yok | yıllardır | yıllardır |

29 Aralık 2026 itibarıyla. Düzeltmeler memnuniyetle karşılanır.

## Hız

Saniyedeki 100 baytlık mesaj sayısı; Mosquitto aynı 2 çekirdekli Linux makinede, beş ölçümün ortancası (Python için üç):

| | iyi-mqtt | Paho (Go) | Paho (Python) |
|---|---|---|---|
| QoS 1, tek tek | 19.500 | 15.700 | 5.400 |
| QoS 1, 50'si aynı anda | 151.000 | 48.000 | 10.100 |
| QoS 0, gönderip alma | 200.300 | 111.500 | 17.800 |
| Bellek | 14 MB | 14 MB | 116 MB |

*Tek tek*: sıradaki mesaj, broker'ın onayı gelince gönderilir. *50'si aynı anda*: bunu elli görev yan yana yapar. *Gönderip alma*: mesajın ikinci bir istemciye ulaşması da sayılır.

Broker'da bekleyen QoS 1 mesajlar saniyede 85.000 hızla alındı; her birini program onaylayınca 75.000 (30 Aralık 2026).

MQTT 5.0 ile hız yaklaşık aynıydı. Dosyadan geçen kuyrukta hız saniyede 6.200 mesajdı; yavaş diskte çok daha az olur.

Kütüphaneyi buna bakarak seçme: bir tesis saniyede birkaç yüz mesajı nadiren geçer, üçü de bunu rahatça taşır ve diğerleri yıllardır kullanılıyor. Ölçüm 29 Aralık 2026'da iyi 0.22.0, Mosquitto 2.0.18, paho.mqtt.golang 1.5.0 ve paho-mqtt 2.2.0 ile yapıldı; bu paketin tarafı `bench/speed.iyi` içinde.

## Lisans

[Apache 2.0](LICENSE)
