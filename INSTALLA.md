<!-- coderabbit-ai-generated:v1 -->

# Shift — installazione

Dashboard web per **simulare** una pianificazione. Non invia bump a Discord. Lo ZIP contiene il sito e il server Python, non un APK. Per la prima installazione servono Python 3.12 con venv e pip, connessione Internet e una cartella scrivibile.

1. Estrai tutto lo ZIP. Apri la cartella Shift.
2. Su Windows avvia Avvia.cmd (richiede il launcher py) oppure esegui `py -3.12 start.py`. Su macOS e Linux apri il terminale nella cartella ed esegui `python3.12 start.py`.
3. Aspetta “Application startup complete”. Apri http://localhost:8080/login e scegli **Create local account**. Crea un utente nuovo; gli account di autobumper.cc non sono importati.
4. In Settings → Accounts aggiungi un profilo di prova. Su Home scegli Add server, inserisci nome e canale, salva e attiva Auto bump. In Activity vedrai le simulazioni. Queue bump conserva l’orario previsto; Bump now forza una simulazione.
5. Lascia aperto il terminale durante l’uso. Per interrompere premi Ctrl+C. Per ripartire ripeti il punto 2. I dati restano in data/. Se la porta 8080 è occupata imposta la variabile SHIFT_PORT prima dell’avvio e usa la porta corrispondente in PUBLIC_URL per OAuth.

## Telefono e hosting

L’avvio locale ascolta solo sul computer. Per usare il sito dal telefono, installalo su un server raggiungibile in HTTPS seguendo README.md (Docker, VPS, Railway). Apri il dominio dal telefono e scegli “Aggiungi alla schermata Home” nel menu del browser. Il server deve restare attivo. Nessuna modalità offline.

Per un uso privato limita l’accesso alla rete degli operatori: la registrazione locale è aperta. I link di assistenza e recensione puntano alla community Discord del riferimento. Le immagini dei profili e dei server sono esempi statici. Prima di distribuire il sito a terzi personalizza link, immagini e marchio.

## Diagnostica

- Se manca venv, installa il modulo venv della tua versione di Python. Se il download dei pacchetti fallisce controlla la connessione e rilancia.
- /healthz restituisce 503 se il database è indisponibile o il pianificatore non completa un ciclo da almeno 15 secondi. Guarda il terminale o i log del container. Se il browser perde la connessione conserva le ultime schede e segnala che gli orari potrebbero essere vecchi.
- Non sovrascrivere .env o data/ durante gli aggiornamenti. Per un backup ferma il server e copia entrambi in un posto privato.
- Discord OAuth è opzionale e richiede una propria applicazione Discord. Vedi README.md. Non inserire token utente.
