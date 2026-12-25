# Wijzigingen

## 2.7.2 (Windows)
- Live-tv start het bestaande herstelproces na 45 seconden onafgebroken openen of bufferen. Spontaan herstel annuleert de retry.
- Betrouwbaardere klik- en hover-events bij posters.
- De regressietest voor gelijktijdige synchronisatie controleert echte conflicten zonder verlies van kijkvoortgang.

## 2.7.1 (Windows)
- Het zoekicoon sluit aan op de onderliggende achtergrond zonder donker vierkant.
- Zoeken vanuit Films, Series of Live-tv toont alleen resultaten uit die categorie. Zoeken vanuit Ontdekken blijft algemeen.
- Bij de eerste start kun je meteen een IPTV-bron koppelen of kiezen voor ‘Later’.

## Zono TV 2.5.0 (LG webOS en Android TV)
- Stel met de afstandsbediening een slaaptimer in: 15, 30, 60 of 90 minuten, of het einde van de huidige aflevering.
- Live-tv toont de herstelstatus na een onderbreking. Druk op OK of kies ‘Nu opnieuw proberen’ om onmiddellijk opnieuw te verbinden.
- Zono onthoudt in de bibliotheek je categorie, geladen titels, scrollpositie en geselecteerde titel wanneer je terugkeert uit de detailfiche.
- ‘Verder kijken’ krijgt voorrang op Ontdekken. De afspeel- en pauzetoetsen op de afstandsbediening werken ook als afzonderlijke toetsen.
- Wissel per profiel tussen het oorspronkelijke abonnement en maximaal vier extra bronnen. Extra bronnen bewaren hun kijkgegevens lokaal en afzonderlijk.
- Android TV negeert late meldingen van een vorig kanaal of een vorige afspeelpoging.

## 2.7.0 (Windows)
- Gebruik de Windows-mediatoets voor afspelen en pauzeren, ook als je in een ander venster werkt.
- Stel in de speler een slaaptimer in: 15, 30, 60 of 90 minuten, of tot het einde van de huidige aflevering.
- Wissel tussen maximaal vijf bronnen binnen één profiel. Bibliotheek, favorieten, kijklijsten en voortgang blijven per bron gescheiden.
- Live-tv toont wat er bij een onderbreking gebeurt en biedt de knop ‘Nu opnieuw proberen’.
- Na het sluiten van een detailfiche onthoudt Zono je scrollpositie, filters en geladen pagina’s.
- Op de startpagina krijgt ‘Verder kijken’ voorrang op de andere aanbevelingen.

## 2.6.0
- Tik op het info-icoontje om de beschikbare info bij een film of serie te zien, zonder je plaats te verliezen.
- Filter films, series en zoekresultaten op jaar en ‘Nog niet gezien’.
- Maak eigen kijklijsten per profiel en voeg titels toe via hun infofiche.
- Zono onthoudt per serie herkenbare ingebouwde audio- en ondertitelsporen, ook ‘Uit’ voor ondertitels.
- Herverbinden blijft niet meer hangen als de videospeler de stream niet meteen kan heropenen.
- Minder werk bij het voorbereiden van grote bibliotheken tijdens de opstart.

## 2.5.0
- Films en Series beginnen met 24 titels. Met de knop ‘Meer tonen’ onderaan laad je telkens 24 extra titels; scrollen laadt geen nieuwe kaarten meer.
- Film- en serielijsten openen sneller en doen minder werk tijdens het scrollen.

## 2.4.9
- Het kleine live-tv-beeld kan nu pauzeren en hervatten zonder naar groot scherm te gaan. Dubbelklikken opent nog steeds groot scherm.

## 2.4.8
- Bij het scrollen door grote zoekresultaten doet Zono minder werk bij het tonen van nieuwe film- en seriekaarten.
- Zono komt in de Microsoft Store. De Store-versie wordt door de Store bijgewerkt (de eigen updater staat daar uit) en is door Microsoft ondertekend. `tools/build_msix.py` maakt het pakket.
- In de statistiek staat bij de Store-versie "Store", zodat je ziet hoeveel mensen Zono via de Store gebruiken.

## 2.4.7
- "Meer tonen" bij films, series en zenders voegt de volgende titels onderaan toe: geen zwart scherm meer en je blijft op je plaats (voorheen werd de hele pagina opnieuw opgebouwd).
- Scroll je naar het einde van zo'n lijst, dan komen de volgende titels vanzelf.
- Zoeken: de postertjes in het zoekvak laden meteen. Ze hebben eigen werkers en wachten niet meer achter de honderden posters van de pagina eronder.
- Een afbeeldingsserver die niet antwoordt, houdt Zono niet meer op: hoogstens 10 seconden per afbeelding (voorheen tot 24), en na drie keer wordt die server twee minuten overgeslagen, zodat meteen de getekende poster verschijnt.

## 2.4.6
- De ronde zoekknop rechtsboven kreeg soms een vierkant in de kleur van een vorige slide. Opgelost: hij volgt nu elke slide, ook nadat de pagina opnieuw opgebouwd werd.
- Nieuw icoon voor "Updates zoeken" (de pijl hing los naast de cirkel).

## 2.4.5
Sneller bij grote bibliotheken, en zien wat er bij gebruikers misgaat.
- Opstarten met 80 000 titels: ongeveer 1,6 s in plaats van 3,1 s. Ontdekken, Films en filmpagina's openen twee tot drie keer sneller.
- Posters worden met hoogstens twee tegelijk bewerkt en wachten even terwijl het scherm opbouwt of scrolt; downloaden gaat gewoon parallel.
- Zoeken: geen haperingen meer bij sommige letters.
- Updater: kijkt naar het echte versienummer in Zono.exe en installeert een release met het verkeerde bestand niet. (De release 2.4.4 bevatte per vergissing het programma van 2.4.3, waardoor Zono steeds opnieuw "bijwerkte" naar 2.4.3.)
- Anonieme gezondheid bij de dagelijkse statistiek (uit te zetten): crashes, vastlopers, haperingen per scherm, opstarttijd, soort fouten en of updates lukken. Nooit titels, zenders of wat je kijkt. Zie zono.be/privacy.html.

## Zono TV 2.4.5 (LG en Android TV)
- Zoeken toont Films, Series en Live TV in aparte rijen, beste treffers eerst.
- De Android-app van zono.be/apk kijkt zelf naar nieuwe versies en biedt ze aan (de Play Store-versie wordt door Play bijgewerkt).
- Afsluitvenster bij Terug op Ontdekken; anonieme gezondheid bij de statistiek.

## 2.4.4
Updates die je ook echt ziet, en sneller bij grote bibliotheken.
- Na een update toont Zono altijd "Bijgewerkt naar …" met wat er nieuw is, ook als je Zono gewoon opnieuw opende (de meeste mensen klikten nooit op "Herstarten" en zagen dus niets).
- Komt een update binnen terwijl je kijkt, dan verschijnt het venster zodra je stopt, niet alleen een korte melding.
- Zono zoekt ook elke 4 uur naar updates, niet alleen bij het opstarten.
- De knop "Updates zoeken" toont hoe ver de download is.
- Houdt een virusscanner de update tegen, dan zegt Zono dat nu, in plaats van stil te mislukken.
- Updates, het ophalen van je bibliotheek, opslaan en synchroniseren hebben eigen werkers: filminfo, afleveringen en ondertitels wachten niet meer achter een download van 90 MB of een lijst van 80 000 titels.
- Het verversen van je bibliotheek (kort na het opstarten) gebeurt op de achtergrond: het scherm bevriest daarbij niet meer.
- Zoeken: het kader rond de resultaten wordt tien keer sneller getekend; typen gaat ongeveer twee keer zo vlot.

## 2.4.3
Soepeler scrollen.
- De pagina scrolt nu per pixel. Voorheen sprong hij telkens 24 pixels, waardoor scrollen schokkerig aanvoelde, en bleef de scroll-animatie na elke draai aan het wieltje op de achtergrond doorlopen.
- Op Windows vraagt Zono tijdens het scrollen en bij overgangen om nauwkeurige timers: standaard tikt Windows maar om de 15,6 ms, waardoor Zono maar ongeveer 30 beelden per seconde haalde.
- Scrollen loopt op de klok: een beeld dat wat later komt, schuift verder in plaats van alles te vertragen.
- Rijen op Ontdekken tekenen hun kaarten op één vlak: de startpagina bestaat uit zo'n 80 onderdelen in plaats van 810, wat Windows veel sneller verplaatst.
- Tijdens het scrollen wachten binnenkomende posters en het zoekknopje even, zodat elk beeld op tijd klaar is.
- Zijwaarts scrollen in rijen en de pijltjes in de tv-gids glijden nu ook vloeiend.

## 2.4.2
- Top 10 op Ontdekken: nu de best beoordeelde films die je provider de laatste 60 dagen toevoegde ("Top 10 nieuwe films"), zodat de rij meewisselt met wat nieuw is. Weinig nieuwe films: Zono kijkt verder terug (120 dagen, een jaar); zonder datums: de beste films van allemaal.
- De grote slideshow bovenaan Ontdekken loopt soepeler: de volgende slide wordt op de achtergrond voorbereid en de overgang loopt op de klok (0,4 s), ook op tragere pc's.
- De installatie start niet twee keer tegelijk (twee installers hielden elkaars Zono.exe vast) en zegt duidelijk wanneer een virusscanner Zono.exe tegenhoudt.

## 2.4.1
- Nieuwe knop "Updates zoeken" in de zijbalk, onder Instellingen: kijkt meteen of er een nieuwe Zono is. Staat er al een update klaar, dan opent de knop meteen het venster met "Nu herstarten".
- De installatie sluit een geopende Zono zelf netjes af en schrijft Zono.exe eerst naar een nieuw bestand: geen "Fout bij het schrijven naar bestand" meer.
- Versienummer hoger dan de proefversie 2.4.0, zodat ook pc's met 2.4.0 deze update automatisch krijgen.

## 2.3.9
Stabiliteit (Windows).
- Bestanden overleven een crash of stroomonderbreking: je bibliotheek, favorieten, "Verder kijken" en profielen worden eerst volledig naar de schijf geschreven, en de vorige versie blijft als reserve bewaard. Is een bestand toch beschadigd, dan gebruikt Zono de reserve in plaats van je provider te vergeten.
- Een beschadigd bestand met favorieten en voortgang laat je bibliotheek en provider niet meer verdwijnen.
- Afsluiten lukt altijd: als een stream niet wil stoppen, gaat het venster toch dicht en worden opnames en voortgang toch bewaard.
- Windows afsluiten of afmelden met Zono open telt niet meer als crash (geen onnodige "veilige start").
- Kies je bij het afsluiten "Nee" (opname of download bezig), dan blijft Zono echt bewaakt.
- Harde crashes en een vastgelopen scherm (45 seconden geen reactie) worden nu in het logboek gezet, met waar Zono op dat moment mee bezig was. Zo staat het bij "Probleem melden".
- Fouten in achtergrondtaken komen in het logboek in plaats van stil te verdwijnen.
- "Stop" vanaf je gsm (afstandsbediening) gebeurt nu veilig op het scherm-thread.
- De synchronisatie tussen je toestellen blijft lopen, ook na een fout.

## 2.3.8
- Koppelen tussen je toestellen: "Verder kijken", favorieten en je laatste zender gaan mee tussen Windows, LG en Android TV met hetzelfde abonnement. Kijk een film half op je pc en kijk verder op je tv (en omgekeerd); wat je ergens uitkeek, verdwijnt overal uit "Verder kijken".
- Volledig versleuteld (NaCl secretbox): de sleutel wordt op je toestel gemaakt uit je abonnement en komt nooit op zono.be; de server bewaart alleen een pakketje dat hij niet kan openen.
- Koppelcode als alternatief (gedeeld abonnement, afspeellijst): Instellingen › Je andere toestellen.
- Server: `api/sync.php`.

## 2.3.7
Vanaf nu één versienummer voor Zono op Windows, LG en Android TV. (De vorige Windows-versie heette in de app 2.4.0, op GitHub v2.3.4.)
- Updates: Zono zoekt de nieuwste release mét Windows-programma, zodat een release van de tv-apps de Windows-updates nooit meer verbergt.
- Wat er nieuw is bij een update toont nu de juiste taal, ook als de releasetekst kopjes als "### Nederlands" gebruikt.

## 2.4.0 (gepubliceerd als v2.3.4)
- TV-gids voor M3U-afspeellijsten via XMLTV: de link uit de afspeellijst (url-tvg) of zelf ingevuld bij het koppelen.
- Zoeken in de TV-gids: zoekresultaten tonen ook programma's van vandaag en morgen op je zenders.
- Herinneringen: "Herinner me" bij een programma, met een melding (en knipperende taakbalk) als het begint.
- Serie-opnames: "Elke aflevering opnemen" plant automatisch de volgende afleveringen in; beheren bij Downloads.
- Ondertitels zoeken via OpenSubtitles in de speler (gratis sleutel, taal instelbaar).
- Probleem melden vanuit de app (bericht + opgeschoond logboek naar support@zono.be).
- Anonieme gebruiksstatistieken (uit te zetten) en privacyverklaring op zono.be/privacy.html.
- Server-scripts voor zono.be in `server/`.
- Download- en opnamemappen hebben vaste namen, ongeacht de taal.

## 2.3.3
- Installer `Zono-Setup.exe` (NSIS): installeert per gebruiker zonder beheerdersrechten, snelkoppelingen "Zono" in Startmenu en op het bureaublad, vermelding in Instellingen › Apps met verwijderknop (vraagt of je gegevens bewaard blijven). In vier talen.
- De updater houdt het versienummer in Instellingen › Apps bij.

## 2.3.2
- Een melding in de app als er een update klaarstaat, met wat er nieuw is (uit de releasetekst, in de taal van de app). Na de update: "Bijgewerkt naar Zono …" met de nieuwigheden.
- Zono installeert zichzelf bij de eerste start in %LOCALAPPDATA%\\Zono, met een snelkoppeling "Zono" in het Startmenu en op het bureaublad.
- Het programma heet nu "Zono" in Taakbeheer en bij Eigenschappen (versie-informatie in Zono.exe).

## 2.3.1
- In het volumemixer van Windows heet het geluid nu "Zono" in plaats van "VLC media player (LibVLC …)".
- 4K-zenders staan eerst in Live TV en de gids (uit te zetten bij Instellingen › Afspelen).

## 2.3.0
- Automatische updates: Zono zoekt bij het starten naar een nieuwe release op GitHub, haalt `Zono.exe` op de achtergrond binnen (gecontroleerd met de SHA-256 van GitHub) en vraagt om te herstarten. Niets verwijderen of opnieuw installeren.
- Zono komt in het Startmenu; oude uitgepakte versies worden opgeruimd.
- Instellingen › Updates: aan/uit en "Nu zoeken naar updates".

## 2.2.2
- Fout opgelost: Escape in volledig scherm, nadat de bedieningsbalk vanzelf verdwenen was, gaf "window isn't packed". Met een test die precies dat nadoet.

## 2.2.1
- Posters als de beeldserver van de provider niet bestaat of geblokkeerd is: Zono gebruikt de foto's uit de filminfo van de provider (vaak TMDB) of, met een TMDB-sleutel, TMDB zelf, en onthoudt per titel wat werkte (art.json).
- Servernamen die de DNS van je internetprovider blokkeert, worden opgezocht via beveiligde DNS (Cloudflare/Google).
- Een server die niet bestaat wordt 10 minuten overgeslagen in plaats van bij elke poster opnieuw te wachten.
- Eén ontbrekende poster (404) komt niet meer als melding in het logboek.

## 2.2.0
- Zono in vier talen: Nederlands, Français, English, Deutsch (Instellingen › Algemeen › Taal; volgt standaard Windows).
- Posters en achtergronden laden betrouwbaarder: andere route bij een systeemproxy, http/https-terugval, browser-herkenning; een melding in het logboek als een beeldserver niet antwoordt.
- De app gaat als gecompileerde code in de exe.
- Licentie: PolyForm Strict 1.0.0.

## 2.1.2
- Zoeken: elke extra letter zoekt alleen nog in de vorige treffers (veel sneller bij grote bibliotheken).
- Live TV opent sneller: de eerste zenders verschijnen meteen, de rest wordt erbij geladen.
- Ontdekken: landen- en genrerijen worden één keer berekend en onthouden.
- Posters: het hover-beeld wordt pas gemaakt als je erover gaat; binnenkomende posters worden in kleine porties verwerkt (vloeiender scrollen tijdens het laden).
- Testsuite (45 tests) en GitHub-bestanden toegevoegd.

## 2.1.1
- Afleveringstitels opgeschoond ([ALL], S01E01), soepeler scrollen en wisselen van pagina, bibliotheek één keer per opstart vernieuwd.

## 2.1
- Oorzaak van vastlopende pc's opgelost: een timer werd steeds opnieuw ingepland.
