# Bekannte Fallstricke

## Amazon
- **Stoppzahl fällt kurz weg:** Amazon meldet auf den letzten Metern mal „Du bist der nächste Halt“, eine Minute später nur „In Zustellung“ ohne Stoppzahl, obwohl das Paket noch nicht zugestellt ist. Was dabei steuert (1-Minuten-Abfrage, Position des Lieferwagens), darf deshalb nicht allein an der aktuellen Stoppzahl hängen: `update_final_stretch` in `amazon_coordinator.py` hält eine Sendung bis zur Zustellung (höchstens 2 Stunden ohne neue Stoppzahl) auf dem letzten Stück.
- **Wechselnde Schreibweise der Zustellzusage:** „Ankunft Donnerstag“ und „Zustellung: Donnerstag“ wechseln sich zwischen zwei Abrufen ab. `_compose_status` in `amazon_api.py` vereinheitlicht das, sonst löst jeder Wechsel eine Benachrichtigung aus.
