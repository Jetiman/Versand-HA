
<p align="center"><img src="https://raw.githubusercontent.com/Jetiman/Versand-HA/master/custom_components/paketverfolgung/brand/icon@2x.png" width="320" alt="Paketverfolgung"></p>

# Paketverfolgung für Home Assistant

Zeigt den Status deiner Paketsendungen als Sensoren und als eigene Seitenleisten-Oberfläche in Home Assistant an. Zwei Wege, die sich beliebig kombinieren lassen:

- **Sendungsnummern** – du trägst Nummern ein, der Anbieter (**DHL**, **DPD**, **Hermes** oder **UPS**) wird pro Nummer automatisch erkannt.
- **DPD-Konto** – Login mit deinem myDPD-Konto, alle Sendungen werden automatisch erkannt.
- **DHL-Konto** (optional, *experimentell*) – eigener Eintrag „DHL-Konto“: Login mit deinem DHL-Konto, alle Sendungen des Kontos werden automatisch erkannt.
- **Hermes-Konto** (optional) – Login mit deinem myHermes-Konto, alle an dich unterwegs befindlichen Sendungen („Empfangsübersicht“) werden automatisch erkannt.
- **Amazon.de-Konto** (optional) – Login mit deinem Amazon-Konto, laufende Lieferungen werden automatisch erkannt (inkl. tatsächlichem Zusteller). ⚠️ Sicherheitshinweis unten beachten.
- **Picnic-Konto** (optional, *experimentell*) – Login mit deinem Picnic-Konto, deine Lebensmittel-Lieferungen werden mit Lieferfenster und Live-Ankunftszeit erkannt.

<p align="center"><img src="https://raw.githubusercontent.com/Jetiman/Versand-HA/master/docs/panel.jpg" width="320" alt="Paketverfolgung-Oberfläche in der Home-Assistant-Seitenleiste"></p>

## Installation über HACS

1. HACS öffnen → **Integrationen** → Menü (⋮) → **Benutzerdefinierte Repositories**.
2. Dieses Repository als URL eintragen, Kategorie **Integration** wählen, hinzufügen.
3. „Paketverfolgung“ in HACS suchen und installieren.
4. Home Assistant neu starten.

**Einstellungen → Geräte & Dienste → Integration hinzufügen → „Paketverfolgung“** ausführen und wählen, was du hinzufügen möchtest. „Sendungsnummern“ und „DPD-Konto“ können parallel eingerichtet sein.

> ⚠️ **Hinweis:** Alle genutzten Schnittstellen sind **inoffiziell** (keine dokumentierten APIs). Sie können sich jederzeit ohne Vorwarnung ändern.

## Sendungsnummern (DHL, DPD, Hermes & UPS)

1. „Sendungsnummern (DHL, DPD, Hermes & UPS)“ wählen.
2. Eine oder mehrere Nummern eingeben (nach jeder Nummer Enter). Der Schritt kann leer übersprungen werden.
3. Optional deine **PLZ** hinterlegen – manche DPD-Sendungen sind ohne Empfänger-PLZ nicht öffentlich abrufbar.

Bei der nächsten Aktualisierung wird jede Nummer der Reihe nach bei DHL, DPD und Hermes nachgeschlagen (UPS-Nummern im Format `1Z…` gehen direkt zu UPS). Der erkannte Anbieter wird gemerkt (auch über einen Neustart hinweg) und danach nur noch dieser abgefragt.

Liegt die Erkennung mal daneben, lässt sich der Anbieter pro Sendung fest vorgeben – auf der Detailseite in der Oberfläche über das Auswahlfeld „Anbieter", oder per Dienst `paketverfolgung.set_tracking_carrier` (`carrier: dhl` / `dpd` / `hermes` / `ups` / `auto`).

Jeder Sendung lässt sich ein **eigener Name** geben (Detailseite → Feld „Name", oder Dienst `paketverfolgung.set_tracking_name`) – gilt auch für Sendungen aus dem DPD-Konto. Leeres Feld = Anbieter-Name.

- **DHL:** öffentliche Sendungsverfolgungs-Suche (kein Login), inkl. komplettem Verlauf und Zustellzeitfenster.
- **DPD:** versucht die frühere öffentliche „Parcel Life Cycle“-Verfolgung von tracking.dpd.de. **DPD hat diese Verfolgung im April 2026 abgeschaltet** – die Nummernsuche liefert daher meist nichts mehr. Für DPD bitte das **DPD-Konto** (siehe unten) nutzen.
- **Hermes:** öffentliche Sendungsverfolgung von myhermes.de (v2-API `api.my-deliveries.de`), inkl. Verlauf und Zustellzeitfenster (Beitrag von [@dominikramachers](https://github.com/dominikramachers), [#4](https://github.com/Jetiman/Versand-HA/pull/4)).
- **UPS:** öffentliche Sendungsverfolgung von ups.com (kein Konto, kein API-Schlüssel), inkl. Verlauf mit Ort. **Achtung, stark begrenzt:** UPS beantwortet pro Internetanschluss nur etwa 3 Abfragen und danach nur noch rund **eine alle 75 Minuten** – für alle UPS-Sendungen zusammen. Updates kommen also im Stundentakt, nicht im Minutentakt; mehrere UPS-Sendungen teilen sich das Kontingent reihum. Zugestellte Sendungen werden nicht mehr abgefragt. Nach einem Fehler oder Hänger pausiert UPS für 2 Stunden, denn zu frühes Nachfragen verlängert UPS' Schweigen. Das Kontingent wird gespeichert, ein Neustart füllt es nicht auf. Nummern, die nicht mit `1Z` beginnen, lassen sich über „Anbieter“ fest auf UPS setzen.

> ℹ️ Die DPD-**Nummernsuche** hängt an `tracking.dpd.de`, das DPD 2026 abgeschaltet hat (das neue Portal `my.dpd.de` fragt Postleitzahl und ein Bild-CAPTCHA ab und lässt sich nicht automatisieren). DHL, Hermes und UPS sind nicht betroffen.

**Nummern später hinzufügen/entfernen:** Zahnrad-Symbol beim Eintrag „Sendungsnummern“ – dort auch PLZ und Aktualisierungsintervall (Standard: 15 Minuten). Oder über den Dienst `paketverfolgung.add_tracking_number` bzw. das Eingabefeld in der Oberfläche.

Eine Nummer, die keinem Anbieter zugeordnet werden kann, bleibt mit dem Status **„In Prüfung“** in der Liste und wird bei jeder Aktualisierung erneut bei allen Anbietern geprüft – solange, bis du sie löschst oder den Anbieter manuell festlegst.

## DPD-Konto

Meldet sich mit deinem **myDPD-Konto** an – so wie du es auf der DPD-Webseite tust – und zeigt automatisch **alle** Sendungen deines Kontos (gesendet, empfangen, Retouren) an, keine manuelle Eingabe nötig. Der Verlauf stammt aus den Stationen, die DPD im Konto anzeigt (Auftrag übergeben, unterwegs, im Zustellzentrum, in Zustellung, zugestellt); DPD nennt dort nur den **Tag**, keine Uhrzeit. Die frühere Anbindung über die App-Schnittstelle gibt es nicht mehr: DPD verlangt dort seit Oktober 2026 einen Geräte-Nachweis von Google, den nur die echte App liefern kann.

Sendungen erscheinen im Konto, wenn DPD sie deiner E-Mail-Adresse zuordnet (z. B. über die Paketankündigung) oder du sie in myDPD hinzufügst.

> ℹ️ Verlangt DPD beim Login ein **CAPTCHA**, kann Home Assistant das nicht beantworten (und umgeht es nicht). Die Integration behält dann die zuletzt bekannten Sendungen, wartet **6 Stunden** bis zum nächsten Anmeldeversuch und schreibt eine Warnung ins Log; einmal im Browser auf dpd.com anzumelden kann das CAPTCHA beseitigen. Beim Einrichten oder Neu-Einrichten wird immer sofort ein echter Versuch gemacht.

*Danke an [ha-parcel-integrations/ha-dpd](https://github.com/ha-parcel-integrations/ha-dpd) (MIT): Der Ablauf (Login, Portal, Paketliste) und die Seitenkennungen stammen aus der Arbeit an dessen Deutschland-Anbindung.*

Das Passwort wird nur lokal in Home Assistant gespeichert (wie bei jeder anderen Cloud-Integration).

> ℹ️ **Retouren** (DPD-Rücksendungen sowie Sendungen, deren Status „Rücksendung“/„Retoure“ nennt) zählen nicht bei **„In Zustellung“** mit und lösen keine Benachrichtigungen aus. Sie bleiben als Sensor und im Panel sichtbar.

## DHL-Konto (optional, experimentell)

„Eintrag hinzufügen“ → **„DHL-Konto“**. Danach erscheinen alle **nicht archivierten Sendungen deines DHL-Kontos** automatisch als Sensoren (Verlauf, Zustellfenster usw. wie bei einer eingetragenen DHL-Nummer). Ein Eintrag pro Konto, Aktualisierungsintervall in den Optionen. Es wird **kein Passwort** gespeichert, nur die OAuth-Sitzung von DHL; sie wird selbstständig erneuert.

Die Anmeldung läuft über den Login der DHL-App und hat einen Haken: Nach dem Anmelden zeigt DHL die Weiterleitungsadresse `dhllogin://…` **nicht** im Browser an – sie taucht nur in der **Konsole der Entwicklerwerkzeuge** auf. So gehst du vor:

1. In einem neuen Browser-Tab die Entwicklerwerkzeuge mit **F12** öffnen und auf den Reiter **Konsole** wechseln (am einfachsten in Chrome, Edge oder Firefox). Leert sich die Konsole beim Weiterleiten, „Protokoll beibehalten“ (*Preserve log*) einschalten.
2. In **demselben Tab** den Login-Link aus Home Assistant öffnen und mit dem DHL-Konto anmelden.
3. Die Seite bleibt danach scheinbar leer. In der Konsole erscheint eine Meldung mit einer Adresse, die mit `dhllogin://` beginnt. Diese Adresse – oder einfach die ganze Zeile – kopieren und in das Feld in Home Assistant einfügen. Die Adresse gilt nur kurz und nur einmal; bei einem Fehler den Link erneut öffnen.

Tipp: Auf manchen Android-Handys (ohne installierte DHL-App) landet der Browser nach der Anmeldung auf einer Fehlerseite, auf der die `dhllogin://…`-Adresse in der Adresszeile steht. Dann reicht es, sie von dort zu kopieren, ganz ohne Entwicklerwerkzeuge.

Wird die Sitzung von DHL irgendwann abgelehnt, fragt Home Assistant nach einer **erneuten Anmeldung** (gleiches Vorgehen). Ist DHL nur kurz nicht erreichbar, bleiben die bekannten Sendungen erhalten.

- Der Eintrag ist unabhängig von „Sendungsnummern“. Steht dieselbe Sendung dort **und** im DHL-Konto, gibt es zwei Sensoren – dann die Nummer im Eintrag „Sendungsnummern“ entfernen.
- **Retouren** („Rücksendung an den Absender“) werden vom DHL-Konto gar nicht erst angelegt.
- **Archiv:** Sobald eine Sendung in der DHL-App archiviert ist, führt DHL sie nicht mehr in der Kontoliste, und die Integration zeigt sie nicht mehr an. Ihr Sensor wird dann **automatisch samt Registry-Eintrag gelöscht** (auch beim Start, falls er als „nicht verfügbar“ übrig geblieben ist), damit keine Reste entstehen. Bei einem kurzen DHL-Ausfall wird nichts gelöscht.
- Als Name einer Sendung dient der **Sendungsname aus der DHL-App** (meist der Absender/Verkäufer, bzw. was du dort selbst eingetragen hast), sonst `DHL <Sendungsnummer>`. Ein in Home Assistant vergebener eigener Name hat weiterhin Vorrang. Der Name steht nur in der Kontoliste von DHL, nicht in der öffentlichen Suche – er gilt daher nur für Sendungen des Eintrags „DHL-Konto“, nicht für von Hand eingetragene Sendungsnummern.
- Der Diagnose-Sensor **„DHL-Konto Erkennung“** zeigt das Ergebnis der letzten Abfrage (`N Sendung(en) erkannt` oder eine Fehlermeldung).
- Der frühere Schalter beim Eintrag „Sendungsnummern“ (Zahnrad-Menü) ist entfernt; die DHL-Verbindung läuft nur noch über den eigenen Eintrag „DHL-Konto“. Ein noch aktiver Altschalter läuft bis zum nächsten Speichern der Optionen weiter und wird dann abgeschaltet – danach den Eintrag „DHL-Konto“ anlegen.

> ℹ️ Die Login-Parameter stammen aus der DHL-App und sind inoffiziell – ändert DHL sie, muss die Anmeldung ggf. neu erfolgen oder die Funktion bricht.

Umbau zum eigenen Eintrag (inkl. Neuanmeldung und Retouren-Behandlung) von [@dominikramachers](https://github.com/dominikramachers) ([#6](https://github.com/Jetiman/Versand-HA/pull/6)).

Idee und OAuth-Flow von [@SniperWCW](https://github.com/SniperWCW) ([#1](https://github.com/Jetiman/Versand-HA/pull/1)) – der PR wurde nicht 1:1 übernommen, sondern das Konzept auf aktuellem Stand neu umgesetzt.

## Hermes-Konto (optional)

„Eintrag hinzufügen“ → **„Hermes-Konto“** → mit dem **Benutzernamen** und dem Passwort deines myHermes-Kontos anmelden. Der Benutzername ist bei Hermes nicht unbedingt deine E-Mail-Adresse – er steht auf myhermes.de im Login-Feld „Benutzername“; vergessen? Dort „Benutzername anfordern“. Danach erscheinen alle Sendungen aus deiner **Empfangsübersicht** (auf myhermes.de unter „Mein Konto“) automatisch als Sensoren; Verlauf und – sofern Hermes eines ankündigt – das Zustellzeitfenster kommen aus der öffentlichen Hermes-Verfolgung. Ein Eintrag pro Konto, Aktualisierungsintervall in den Optionen.

- Der Eintrag ist unabhängig von „Sendungsnummern“: bereits dort eingetragene Hermes-Nummern bleiben unverändert. Steht dieselbe Sendung in beiden Einträgen, gibt es zwei Sensoren – dann die Nummer im Eintrag „Sendungsnummern“ entfernen.
- Sendungen aus dem Konto sind immer „empfangen“; eigene Namen funktionieren wie bei DPD (`paketverfolgung.set_tracking_name`).
- ⚠️ Das Passwort wird im Klartext im Home-Assistant-Eintrag gespeichert (auch in Backups), weil Hermes keine Token-Anmeldung anbietet. Die Anmeldung beruht auf der inoffiziellen Web-Schnittstelle von myhermes.de und kann sich jederzeit ändern. Eine Anmeldung mit Captcha oder Zwei-Faktor wird nicht unterstützt.

Beitrag von [@dominikramachers](https://github.com/dominikramachers) ([#5](https://github.com/Jetiman/Versand-HA/pull/5)).

## Amazon.de-Konto (optional)

„Eintrag hinzufügen“ → **„Amazon.de-Konto“** → mit E-Mail und Passwort anmelden (bei aktivierter 2FA folgt ein Schritt für den Einmalcode). Danach werden bei jeder Aktualisierung deine **aktuellen Amazon-Bestellungen** ausgelesen – von „bestellt“ über „versandt“ bis „zugestellt“, mit Status, Trackingnummer, **tatsächlichem Zusteller** (z. B. „Versendet mit DHL“) und dem Amazon-Sendungsverlauf. Jede Sendung wird über die **Amazon-Bestellnummer** identifiziert und bleibt so von der Bestellung bis zur Zustellung dieselbe Entität (`sensor.amazon_<bestellnummer>`). Teilt Amazon eine Bestellung auf mehrere Pakete auf, bekommt jedes Paket eine eigene Entität (`sensor.amazon_<bestellnummer>_2` usw.) mit den Artikeln aus seiner eigenen Sendungsseite, auch ein Paket, das noch keine Trackingnummer hat; es behält seine Entität, wenn die Trackingnummer kommt.

> ⚠️ **Sicherheitshinweis:** Es wird zwar **kein Passwort** gespeichert, aber die **Amazon-Sitzung (Cookies)** – im Klartext im Config-Entry und damit auch in Backups. Diese Sitzung erlaubt vollen Zugriff auf dein Amazon-Konto (Bestellungen, Adressen, Zahlungsmittel). Nur einrichten, wenn dir das bewusst ist.

> ℹ️ Kein offizielles API – die Daten werden aus den Amazon-Seiten gelesen. Amazon blockt Logins aus Rechenzentrums-/VPS-Netzen häufig per CAPTCHA (dann klappt die Anmeldung nicht), ändert die Seiten laufend (kann die Erkennung brechen) und automatisiertes Auslesen widerspricht den Amazon-Nutzungsbedingungen.

Konzept aus [#3](https://github.com/Jetiman/Versand-HA/pull/3) von [@SniperWCW](https://github.com/SniperWCW).

**Letzte Stopps:** Sobald Amazon für eine Sendung „N Stopps entfernt“ oder „Du bist der nächste Halt“ meldet, wird jede Minute abgefragt und (bei Amazon-eigenen Lieferwagen) die Position des Lieferwagens geholt. Das bleibt so bis zur Zustellung, auch wenn Amazon die Stoppzahl zwischendurch weglässt; kommt 2 Stunden lang keine neue Stoppzahl, gilt wieder das normale Intervall.

**Fehlersuche:** Auf der Integrationsseite „Debug-Protokollierung aktivieren“ einschalten. Dann steht pro Amazon-Sendung im Log, was Amazon geliefert hat (`shortStatus`, Kartenhinweis, ob eine Karte vorhanden ist), die erkannte Stoppzahl, das gewählte Abfrageintervall und ob die Position abgefragt und gefunden wurde. Koordinaten und Zugangsdaten werden nicht protokolliert. Beim Ausschalten bietet Home Assistant die Logdatei zum Herunterladen an.

## Was wird angezeigt?

Pro Sendung ein Sensor mit:

- **Zustand:** Klartext-Status (z. B. „In Zustellung“, „Zugestellt“)
- **Attribute:** `tracking_id`, `carrier` (`dhl`/`dpd`/`hermes`/`ups`/`amazon`), `delivery_carrier` (bei Amazon der tatsächliche Zusteller), `group` (Phase), `direction`, `delivered`, `archived` (zugestellt vor über 24 h), `delivered_at` (Zeitpunkt der Zustellung), `tracking_url`, `events` (kompletter Verlauf, neueste zuerst; bei Amazon mit `location`, sofern Amazon einen Ort nennt; wird nicht in der Historie gespeichert), bei DHL zusätzlich `delivery_window_from`/`_to`; bei Amazon `stops_away` (verbleibende Stopps des Lieferwagens) und `vehicle` (Position des Amazon-Lieferwagens auf den letzten 10 Stopps: `latitude`, `longitude`, `position_at`, `accuracy`, `fetched_at`; wird nicht in der Historie gespeichert)

**Aufräumen:** Taucht eine Sendung in den Daten des Anbieters nicht mehr auf (z. B. eine ältere Amazon-Bestellung, die aus der Liste fällt, oder eine entfernte Sendungsnummer), verschwindet ihr Sensor. Damit er nicht nach jedem Neustart als „nicht verfügbar“ in der Entitätenliste stehen bleibt, wird auch sein Registry-Eintrag gelöscht – bei Amazon, Hermes, DPD, Picnic und eingetragenen Nummern erst, wenn die Sendung **3 Stunden** am Stück gefehlt hat und der letzte Abruf erfolgreich war (ein kurzer Aussetzer des Anbieters kostet also keine Sensoren), beim DHL-Konto sofort. Eigene Namen oder Archiv-Markierungen solcher Sendungen bleiben in den Optionen stehen.

**Störungen:** Antwortet DHL, DPD, Hermes, UPS oder Amazon nicht oder nur mit einer Fehlerseite (bei Amazon auch mit einem CAPTCHA), bleiben die Sendungen mit ihrem zuletzt bekannten Stand stehen, bis der nächste Abruf wieder klappt.

**Anmeldung abgelaufen:** Lehnt ein Konto (DHL, DPD, Hermes, Amazon, Picnic) die gespeicherte Anmeldung ab, z. B. nach einem Passwortwechsel, fordert Home Assistant unter **Einstellungen → Geräte & Dienste** zur erneuten Anmeldung auf; der Eintrag bleibt mit Sendungen, Namen und Einstellungen bestehen.

**Verschwundene Sendungen im Archiv behalten (Option):** In der Oberfläche unter den Einstellungen gibt es den Schalter *„Verschwundene Sendungen im Archiv behalten“* (Standard: aus, ein Schalter für alle Konto-Einträge: Amazon, Hermes, DPD, Picnic, DHL-Konto; auch als Dienst `paketverfolgung.set_keep_vanished`). Ist er an, bleibt eine Sendung, die der Anbieter nicht mehr liefert (z. B. eine ältere Amazon-Bestellung oder eine in der DHL-App archivierte Sendung), mit ihrem **zuletzt bekannten Stand** im Archiv und behält ihren Sensor, bis du sie in der Detailansicht mit **„Löschen“** (oder über den Dienst `paketverfolgung.remove_tracking_number`) entfernst. Kommt sie zurück, wird sie wieder normal geführt. Sendungen, die verschwunden waren, *bevor* der Schalter an war, lassen sich nicht wiederherstellen – von ihnen gibt es keinen gespeicherten Stand. Schaltest du ihn wieder aus, verschwinden die behaltenen Sendungen, und das Aufräumen oben gilt wieder.

Zusätzlich zwei **anbieterübergreifende** Sammel-Sensoren:

- **„In Zustellung“** (`sensor.heute_in_zustellung`): Zustand ist die Gesamtzahl der Sendungen, die gerade im Zustellfahrzeug sind; Attribut `shipments` enthält die Liste (inkl. Anbieter), `next_update` den nächsten Abfragezeitpunkt.
- **„Nächste Aktualisierung“** (`sensor.nachste_aktualisierung`, Diagnose): Zeitstempel der nächsten Abfrage – HA zeigt das automatisch als „in X Minuten“.

Dazu je Eintrag (Sendungsnummern, DHL-, DPD-, Hermes-, Amazon-, Picnic-Konto) ein **Button „… aktualisieren“** (z. B. `button.amazon_aktualisieren`): fragt den Anbieter sofort ab, statt auf die nächste Runde zu warten – praktisch für eigene Dashboards. Es gelten dieselben Grenzen wie bei „Jetzt aktualisieren“ in der Oberfläche (bei UPS z. B. das Abfragekontingent). Daneben zeigt je Eintrag der Sensor **„… letzte Aktualisierung“** (z. B. `sensor.amazon_letzte_aktualisierung`, Diagnose) den Zeitpunkt der letzten erfolgreichen Abfrage, ob automatisch oder per Button, auch wenn sich keine Sendung geändert hat. Ein fehlgeschlagener Abruf ändert ihn nicht.

## Benachrichtigungen

In der Oberfläche unten: **Einstellungen** aufklappen → Schalter **„Benachrichtigungen aktivieren“** an → im Feld **„Ziele“** deine `notify.*`-Dienste ankreuzen (z. B. `notify.mobile_app_galaxy_s22`). Mehrere Ziele möglich; ein Filterfeld hilft bei vielen Diensten.

Darunter zwei unabhängige Schalter, die sich nicht gegenseitig beeinflussen: **„Bei neuer Sendung“** und **„Bei Statusänderung“**. Ist einer davon aktiv, schickt die Integration entsprechend direkt eine Nachricht an jedes Ziel – der **Status** steht als Titel (📦), der **Sendungsname** als Text. Keine zusätzliche Automation nötig. Nur **„Bei Statusänderung“** lässt sich zusätzlich auf **„nur wenn eine Sendung in Zustellung geht“** einschränken – „Bei neuer Sendung“ ist davon unberührt.

Zusätzlich wird das Event **`paketverfolgung_notification`** ausgelöst (Daten: `action` = `detected`/`changed`, `tracking_id`, `name`, `carrier`, `delivery_carrier`, `status`, `previous_status`, `group`, `delivered`, `tracking_url`) – falls du die Nachricht lieber selbst per Automation formatieren willst.

Die Einstellung gilt **global** (für alle Einträge, auch später hinzugefügte) und wird über den Dienst `paketverfolgung.set_notifications` gesetzt (Felder, die ein Aufruf weglässt, bleiben unverändert). Der erste Abruf nach dem Aktivieren löst nichts aus (nur Bestandsaufnahme). Archivierte Sendungen und „In Prüfung“ benachrichtigen nicht. Ändert sich nur die Zahl der Stopps oder die Uhrzeit des Lieferfensters (z. B. „heute 15:15 - 17:15“ → „heute 15:30 - 17:30“), gibt es keine neue Nachricht; ein anderer Tag oder ein neuer Status schon.

## Oberfläche („Paketverfolgung“ in der Seitenleiste)

Nach der Einrichtung erscheint automatisch ein eigener Menüpunkt **Paketverfolgung**:

- **Übersicht:** Kacheln (Gesamt / Unterwegs / In Zustellung), eine Zeile „Nächste Aktualisierung in ~X Min“ (Klick = sofort aktualisieren), Eingabefeld „Sendungsnummer hinzufügen (DHL, DPD, Hermes)“ und die nummerierte Liste aller Sendungen – zuletzt geändert zuerst, mit Datum und Uhrzeit der letzten Änderung.
- **Archiv:** 24 Stunden nach der Zustellung wandert eine Sendung in den ausklappbaren Bereich „Archiv“ am Ende der Liste (Kacheln und aktive Liste bleiben so übersichtlich); über den Button „Ins Archiv verschieben“ auf der Detailseite geht das auch sofort, ohne die 24 Stunden abzuwarten. Archivierte Sendungen werden nur noch **einmal pro Tag** geprüft (auch nach einem Neustart, ihre Daten werden dafür gespeichert), bleiben aber inkl. Verlauf abrufbar. Der Zustellzeitpunkt kommt aus dem Verlauf; fehlt er (z. B. DPD-Konto ohne erreichbaren Verlauf), zählt der Zeitpunkt, an dem HA die Sendung zuerst als zugestellt gesehen hat – dieser wird gespeichert und übersteht Neustarts. Das Sensor-Attribut `archived` zeigt den Zustand auch außerhalb der Oberfläche.
- **Detailseite:** Klick auf eine Sendung → aktueller Status, Eckdaten, Link zur Anbieter-Seite, Buttons „Jetzt aktualisieren“ / „Ins Archiv verschieben“ (nur bei bereits zugestellten Sendungen) / „Löschen“, ein **Namensfeld** (eigenes Label statt des Anbieter-Namens), ein Auswahlfeld zum manuellen Festlegen des Anbieters und der **komplette Sendungsverlauf** als Zeitleiste.
- **Einstellungen:** ausklappbarer Bereich am Ende der Übersicht – Button „Integration öffnen“ (Konten, PLZ, Intervall) sowie direkt hier der **Benachrichtigungs-Schalter** und die **Ziel-Liste**.

Reine Weboberfläche ohne zusätzliche Abfragen – zeigt dieselben Daten wie die Sensoren, nur aufbereitet.

## Picnic-Konto (optional, experimentell)

„Eintrag hinzufügen“ → **„Picnic-Konto“** → mit E-Mail-Adresse, Passwort und Land (DE / NL / FR) anmelden. Hat dein Konto die Zwei-Faktor-Anmeldung aktiv, schickt Picnic einen **SMS-Code**, der im nächsten Schritt abgefragt wird. Es wird **kein Passwort gespeichert**, nur die Anmelde-Sitzung von Picnic (sie wird bei jeder Abfrage mit dem von Picnic gelieferten neuen Token aktualisiert; läuft sie ab, bietet Home Assistant die erneute Anmeldung an).

Jede Lieferung wird ein Sensor `sensor.picnic_<lieferungs-id>` und verhält sich wie jede andere Sendung (Panel, Archiv 24 h nach Zustellung, Benachrichtigungen, `delivery_window_from/to`):

| Zustand | Status | Gruppe | Zeitfenster |
| --- | --- | --- | --- |
| bestellt, Lieferung später | „Lieferung geplant am Di. 20.10.“ | registriert | gebuchtes Lieferfenster |
| Liefertag, Wagen noch nicht unterwegs | „Lieferung heute geplant“ | unterwegs | gebuchtes Fenster bzw. Picnics Tagesschätzung |
| Wagen unterwegs | „In Zustellung“ | in Zustellung | **Live-Ankunftsfenster** (auf 5 Minuten gerundet und erst bei einer Verschiebung um mindestens 10 Minuten geändert, damit sich Kalendereinträge und „Zeitfenster geändert“-Meldungen nicht bei jedem Schwanken der Prognose ändern) |
| zugestellt | „Zugestellt“ | zugestellt | gebuchtes Fenster; Zustellzeit im Verlauf |

- **Dynamische Abfrage:** im eingestellten Intervall (Standard 15 min), rund um das gebuchte Fenster alle 3 Minuten, solange der Wagen unterwegs ist jede Minute. Das Zustellfenster steht damit jederzeit in den Sensorattributen, z. B. zum automatischen Anlegen und Verschieben eines Kalendereintrags.
- **Bereits zugestellte Lieferungen:** in den Optionen bestimmt „Zugestellte Lieferungen anzeigen (Tage)“ (Standard 2, 0 = keine), wie lange abgeschlossene Lieferungen aufgelistet bleiben – praktisch zum Testen mit alten Bestellungen. Stornierte Lieferungen werden nicht angezeigt.
- Der Name ist „Einkauf · N Artikel“ und lässt sich wie bei den anderen Anbietern per `paketverfolgung.set_tracking_name` ändern.
- ℹ️ Die Schnittstelle ist die inoffizielle der Picnic-App (dieselbe wie in der Home-Assistant-Kerneinbindung „Picnic“) und kann sich jederzeit ändern. Nur ein Eintrag pro Picnic-Konto.

Beitrag von [@dominikramachers](https://github.com/dominikramachers).

## Bekannte Einschränkungen

- Alle Schnittstellen sind inoffiziell und können bei anbieterseitigen Änderungen brechen. Bitte in diesem Fall ein Issue öffnen.
- Hermes: optionale Konto-Anmeldung (siehe oben, inoffizielle Web-Schnittstelle); ohne Konto müssen Sendungsnummern eingetragen werden. DHL bietet eine optionale Konto-Anmeldung (siehe oben), die aber auf einer inoffiziellen App-Schnittstelle beruht.
- DPD: die Konto-Anbindung liest die Webseiten von myDPD (inoffiziell, kann bei Seitenänderungen brechen); nur ein myDPD-Konto pro Eintrag, Verlauf nur mit Datum. Die Nummernsuche über `tracking.dpd.de` ist seit der Abschaltung durch DPD (April 2026) praktisch wirkungslos (siehe Hinweis oben).
- Hermes: die genutzte Schnittstelle (`api.my-deliveries.de`) ist undokumentiert; falls sich das Antwortformat ändert, fehlt ggf. der Verlauf.
- UPS: inoffizielle Schnittstelle hinter einem Bot-Schutz (Akamai), die nur wenige Abfragen pro Anschluss zulässt (siehe oben). Antwortet UPS gar nicht mehr, steht ein Hinweis im Log; das Kontingent füllt sich mit der Zeit wieder. Bricht der Schutz die Abfrage ab (z. B. aus Rechenzentrums-Netzen), fehlen die UPS-Daten.
- Amazon: kein API, sondern Auslesen der Bestell-/Trackingseiten. Login scheitert aus VPS-/Rechenzentrums-Netzen oft an einem CAPTCHA; die Sitzung läuft regelmäßig ab, dann fragt Home Assistant nach einer erneuten Anmeldung; Amazon-Seitenänderungen können die Erkennung brechen. Die Amazon-Sitzungscookies liegen im Klartext im Config-Entry/Backup. Nur ein Amazon-Konto pro Installation.
- Picnic: inoffizielle App-Schnittstelle; ein Eintrag pro Konto; die Live-Ankunftszeit gibt es nur, solange der Wagen unterwegs ist. Das Anmelde-Token wird nicht dauerhaft garantiert – läuft es ab, fragt Home Assistant nach einer erneuten Anmeldung.
