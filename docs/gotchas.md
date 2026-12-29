# Bekannte Fallstricke

## Abrufe
- **Zeitüberschreitung ist kein `ClientError`:** Läuft das `timeout` von aiohttp ab, kommt ein einfacher `TimeoutError`. Wer nur `ClientError` abfängt, lässt den ganzen Abruf scheitern, und alle Sensoren des Eintrags werden „nicht verfügbar“. Immer `(ClientError, TimeoutError)` abfangen und den Fehler mit `{err!r}` ausgeben, denn der Text eines `TimeoutError` ist leer.
- **Fehlerseite mit Status 200:** DHL liefert bei Wartung HTML statt JSON (`ValueError`), Amazon eine CAPTCHA-Seite ohne Bestellungen. Als leere Liste gelesen wären alle Sendungen weg und beim nächsten Abruf „neu“. Solche Antworten gehören als Fehler gemeldet; `_transient` in `coordinator.py` zeigt dann den letzten Stand weiter.
- **Leere Liste ist ein normales Ergebnis:** Auch ohne Sendungen muss `_poll` ganz durchlaufen. Ein früher Ausstieg überspringt das Archiv der verschwundenen Sendungen und die Bestandsaufnahme für die Benachrichtigungen.

## Benachrichtigungen
- **Wanderndes Lieferfenster:** Während der Zustellung verschiebt Amazon das Zeitfenster („heute 15:15 - 17:15“ → „15:30 - 17:30“ → zurück) mehrmals um eine Viertelstunde. `_stable_status` in `coordinator.py` ersetzt die Uhrzeiten beim Vergleich durch einen Platzhalter (Tag bleibt drin), sonst kommt bei jeder Verschiebung eine Nachricht je Paket.

- **Erster Abruf nach dem Neustart schlägt fehl:** Die Sendung steht dann ohne Daten da, und die ersten echten Daten sähen wie eine Statusänderung aus. War der Zusteller schon bekannt, merkt sich der Platzhalter das in `seen_before`, und es gibt keine Nachricht.
- **Einstellungen liegen je Eintrag:** Bedient werden sie als eine gemeinsame Einstellung, gespeichert sind sie in den Optionen jedes Eintrags. Ein neuer Eintrag übernimmt sie beim Einrichten (`_adopt_notifications` in `__init__.py`).

## Einstellungen und Speicher
- **Optionsdialog ersetzt alle Optionen:** Was `async_create_entry` nicht mitbekommt, ist gelöscht, auch Benachrichtigungen und Archiv-Markierungen. Deshalb immer mit `**self._entry.options` beginnen.
- **Neuanmeldung lädt genau einmal neu:** `_finish_reauth` in `config_flow.py` speichert und lädt den Eintrag neu. Was dort gespeichert wird, muss in `_reload_relevant` (`__init__.py`) ausgenommen sein, sonst lädt der Update-Listener ein zweites Mal und meldet sich doppelt an (bei DPD droht dann ein CAPTCHA).
- **Verzögertes Speichern und Neuladen:** `Store.async_delay_save` schreibt erst nach 30 Sekunden. Wird der Eintrag vorher neu geladen (z. B. nach dem Umbenennen einer Sendung), liest er die alte Datei. Löschungen deshalb sofort mit `async_save` schreiben.
- **Sammelsensor direkt nach dem Start:** Der erste Abruf meldet `SIGNAL_COORDINATOR_UPDATED`, bevor der Eintrag in `hass.data` steht. „In Zustellung“ zählte den zuletzt geladenen Anbieter deshalb bis zum nächsten Abruf nicht mit. `async_setup_entry` sendet das Signal nach dem Eintragen noch einmal.

## Version und Oberfläche
- **Version nur in `manifest.json`:** Ein Release ändert nur diese Datei. Anzeige und Cache-Kennung der Oberfläche (`?v=…`) lesen sie von dort; eine zweite Angabe im Code veraltet, und Browser zeigen die alte Oberfläche weiter.
- **Neu zeichnen löscht Eingaben:** `_render` im Panel ersetzt den ganzen Inhalt und damit auch einen gerade getippten Namen. Was sich jede Minute ändert (Position des Lieferwagens), wird deshalb einzeln ersetzt (`_updateVehicle`). Alles andere, was die Ansicht zeigt, gehört in die Signatur `sig`.

## Hermes
- **Liste und Sendungsverlauf laufen auseinander:** Die Kontoliste meldet „Zugestellt“, während die öffentliche Verfolgung noch „In Zustellung“ zeigt. Der Verlauf wird deshalb weiter abgefragt, bis auch er die Zustellung kennt (höchstens bis zum Archiv); bis dahin gilt der Text der Liste.

## Zustellzeitpunkt
- **DPD-Konto nennt nur den Tag:** Das Datum allein bedeutet Mitternacht, die Sendung käme also Stunden zu früh ins Archiv. `_apply_archive` nimmt deshalb den Zeitpunkt, zu dem sie zuerst als zugestellt gesehen wurde, begrenzt auf diesen Tag.

## Amazon
- **Status-Codes:** Neben dem Text liefert Amazon `shortStatus`. An echten Sendungen gesehen: `ORDER_PLACED`, `IN_TRANSIT`, `OUT_FOR_DELIVERY`, `DELIVERED`. Der Code geht vor, denn „zugestellt“ steht auch in Texten wie „Sendung wird zugestellt.“. Echte Texte dazu: „Bestellt. Zustellung: heute 18h – 22h“, „Versendet. Paket ist in der letzten Lieferstation angekommen. Zustellung: heute“, „In Zustellung. Zustellung heute 13:30 - 15:30“, „Heute zugestellt. Die Sendung wurde im Briefkasten zugestellt“. Einen fehlgeschlagenen Zustellversuch gab es dabei nicht; diese Texte sind angenommen.
- **Sendungsseiten zugestellter Bestellungen:** Sie werden nach dem Archivieren nur noch einmal am Tag gelesen (`_settled` in `amazon_coordinator.py`), weil viele Abrufe eher ein CAPTCHA auslösen.
- **Stoppzahl fällt kurz weg:** Amazon meldet auf den letzten Metern mal „Du bist der nächste Halt“, eine Minute später nur „In Zustellung“ ohne Stoppzahl, obwohl das Paket noch nicht zugestellt ist. Was dabei steuert (1-Minuten-Abfrage, Position des Lieferwagens), darf deshalb nicht allein an der aktuellen Stoppzahl hängen: `update_final_stretch` in `amazon_coordinator.py` hält eine Sendung bis zur Zustellung (höchstens 2 Stunden ohne neue Stoppzahl) auf dem letzten Stück.
- **Wechselnde Schreibweise der Zustellzusage:** „Ankunft Donnerstag“ und „Zustellung: Donnerstag“ wechseln sich zwischen zwei Abrufen ab. `_compose_status` in `amazon_api.py` vereinheitlicht das, sonst löst jeder Wechsel eine Benachrichtigung aus.
- **Bestellung in mehreren Paketen:** Die Bestellkarte nennt nur den ersten Artikel der ganzen Bestellung, und ein Paket ohne Trackingnummer hat noch keine Sendungsnummer. Name und Kennung kommen deshalb von der Sendungsseite des Pakets selbst. Name: `#ordersInPackage-container` (ist auf echten Seiten oft vorhanden, aber leer), dann das Karussell der Lieferzusage `#promise-card-asin-image-carousel`, nur ohne Paket-Container die übrigen `img.asin-image` außerhalb von Empfehlungs-Karussells; bloße ASINs als Bildtext zählen nicht. Den Titel der Bestellkarte bekommt nur eine Bestellung mit einem einzigen Paket, sonst lieber die Bestellnummer als ein fremder Artikel. Kennung: `shipmentId`/`packageIndex` bzw. `itemId` aus dem Link; `bind_package_keys` in `amazon_coordinator.py` merkt sich je Paket Trackingnummer und Amazon-Kennung zum selben Schlüssel.
- **`itemId` → `shipmentId` beim Versand:** Ein noch nicht versandtes Paket hat oft nur eine `itemId`, nach dem Versand `shipmentId`, `packageIndex` und Trackingnummer, ohne sichere Verbindung zwischen beiden. Es bekommt dann eine neue Entität. Bewusst nicht über die `itemId` oder den Artikelnamen zusammengeführt: ein Artikel mit Menge 2 kann auf zwei Pakete verteilt sein, die dann zu einer Entität verschmölzen.
- **Ein Paket aus mehreren Bestellungen:** Amazon packt Artikel verschiedener Bestellungen in ein Paket (gleiche Trackingnummer, verschiedene `orderId`/`shipmentId`) und zeigt auf der Sendungsseite dann auch Artikel der anderen Bestellung, in der eigenen App genauso. `#ordersInPackage-container` trennt die Bestellungen per `.ordersInPackage-doubleOrders-row`; noch nicht ausgewertet, mangels echter Beispielseite.
