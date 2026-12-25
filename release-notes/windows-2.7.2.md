### Nederlands
- Live-tv probeert automatisch opnieuw te verbinden na 45 seconden onafgebroken vastlopen bij openen of bufferen. Bij spontaan herstel wordt de retry geannuleerd.
- Minder kans op fouten bij het aanklikken of bewegen over filmposters.
- De synchronisatieconflicttest controleert expliciet dat twee apparaten kijkvoortgang niet verliezen.

### English
- Live TV enters its existing reconnect flow after 45 seconds of uninterrupted opening or buffering. A stream that recovers on its own cancels the retry.
- Improved reliability of poster click and hover callbacks.
- Added regression coverage for simultaneous device viewing-progress conflicts.

### Français
- La TV en direct lance la reconnexion après 45 secondes de chargement ou de mise en mémoire tampon continus. Si la lecture reprend seule, la tentative est annulée.
- Correction des erreurs liées au survol ou au clic sur les affiches.
- Test de régression renforcé pour les conflits de progression entre deux appareils.

### Deutsch
- Live-TV startet nach 45 Sekunden ununterbrochenem Öffnen oder Puffern den vorhandenen Wiederverbindungsablauf. Bei selbstständiger Erholung wird der Versuch abgebrochen.
- Zuverlässigere Klick- und Mauszeiger-Ereignisse für Filmplakate.
- Verbesserter Regressionstest für Wiedergabefortschritt bei Konflikten zwischen zwei Geräten.

Windows release only. Android and LG packages are separate.