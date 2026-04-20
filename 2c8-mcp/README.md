# 2c8-mcp

**MCP Server für die 2c8 API** – Ermöglicht die Integration von 2c8 (Enterprise Architecture Tool) mit KI-Assistenten und Automatisierungstools über das **Model Context Protocol (MCP)**.

---

## 🚀 **Was ist 2c8-mcp?**

2c8-mcp ist ein **MCP-Server**, der als Brücke zwischen der 2c8-API und MCP-fähigen Clients (z. B. KI-Assistenten wie ich!) dient. Damit kannst du:

- **2c8-Daten direkt in KI-Workflows nutzen** (z. B. für Architektur-Analysen, Dokumentation oder Automatisierung).
- **MCP-fähige Tools mit 2c8 integrieren** (z. B. Cursor, GitHub Copilot, oder andere MCP-Clients).
- **Enterprise-Architektur-Daten programmatisch abfragen und verarbeiten** (z. B. Diagramme, Metadaten, Beziehungen zwischen Elementen).

---

## 🔧 **Installation & Einrichtung**

### Voraussetzungen
- **Node.js** (v18 oder höher)
- **2c8-API-Zugang** (API-Key oder OAuth-Token)
- **MCP-fähiger Client** (z. B. [Cursor](https://www.cursor.com/), [GitHub Copilot](https://github.com/features/copilot), oder ein selbstgebauter MCP-Client)

### Installation

1. **Repository klonen:**
   ```bash
   git clone https://github.com/gtonic/2c8-mcp.git
   cd 2c8-mcp
   ```

2. **Abhängigkeiten installieren:**
   ```bash
   npm install
   ```

3. **Umgebungsvariablen konfigurieren:**
   Erstelle eine `.env`-Datei im Projektverzeichnis mit folgendem Inhalt:
   ```env
   TWOC8_API_KEY=dein_2c8_api_key
   TWOC8_BASE_URL=https://api.2c8.com  # (falls abweichend)
   ```

4. **Server starten:**
   ```bash
   npm start
   ```
   Der Server läuft standardmäßig auf `http://localhost:3000` (oder einem anderen Port, falls konfiguriert).

---

## 📚 **Verwendung mit MCP-Clients**

### Beispiel: Integration mit Cursor oder GitHub Copilot

1. **MCP-Client konfigurieren:**
   Füge den 2c8-mcp-Server in die `mcp.json` oder `settings.json` deines MCP-Clients ein:
   ```json
   {
     "mcpServers": {
       "2c8-mcp": {
         "command": "node",
         "args": ["/pfad/zu/2c8-mcp/dist/server.js"]
       }
     }
   }
   ```

2. **Daten abfragen:**
   Nutze die bereitgestellten Tools im MCP-Client, um z. B.:
   - **Architektur-Diagramme** abzurufen
   - **Metadaten zu Elementen** (z. B. Anwendungen, Schnittstellen) zu lesen
   - **Beziehungen zwischen Elementen** zu analysieren

### Beispiel-Abfragen
- **Liste alle Anwendungen in 2c8 auf:**
  ```
  tools.list_applications
  ```
- **Hole Details zu einer bestimmten Anwendung:**
  ```
  tools.get_application --id <anwendungs_id>
  ```
- **Suche nach Elementen mit einem bestimmten Tag:**
  ```
  tools.search_elements --query "tag:microservice"
  ```

---

## 🛠 **Features & Tools**

| Tool | Beschreibung | Parameter |
|------|-------------|-----------|
| `list_applications` | Liste alle Anwendungen in 2c8 auf | – |
| `get_application` | Hole Details zu einer bestimmten Anwendung | `id` (Anwendungs-ID) |
| `list_diagrams` | Liste alle Diagramme in 2c8 auf | – |
| `get_diagram` | Hole Details zu einem bestimmten Diagramm | `id` (Diagramm-ID) |
| `search_elements` | Suche nach Elementen (z. B. Anwendungen, Schnittstellen) | `query` (Suchbegriff) |
| `get_element_relationships` | Hole Beziehungen eines Elements (z. B. Abhängigkeiten) | `id` (Element-ID) |

---

## 📖 **Dokumentation & Ressourcen**

- **[2c8 API-Dokumentation](https://docs.2c8.com)** (Offizielle API-Referenz)
- **[Model Context Protocol (MCP)](https://github.com/modelcontextprotocol/specification)** (MCP-Spezifikation)
- **[MCP-Server-Beispiele](https://github.com/modelcontextprotocol/servers)** (Offizielle MCP-Server-Implementierungen)

---

## 🤝 **Mitwirken**

Du möchtest mithelfen? Super! Hier sind ein paar Ideen:

- **Bugs melden:** Erstelle ein [Issue](https://github.com/gtonic/2c8-mcp/issues) mit einer detaillierten Beschreibung.
- **Features vorschlagen:** Hast du eine Idee für ein neues Tool oder eine Erweiterung? Lass es uns wissen!
- **Code beitragen:** Forke das Repository, erstelle einen Feature-Branch und reiche einen Pull Request ein.

### Richtlinien für Beiträge
1. Halte dich an die [Code of Conduct](CODE_OF_CONDUCT.md) (falls vorhanden).
2. Teste deine Änderungen lokal, bevor du einen PR einreichst.
3. Dokumentiere neue Features oder Änderungen im Code.

---

## 📜 **Lizenz**

Dieses Projekt ist unter der **MIT License** lizenziert. Siehe [LICENSE](LICENSE) für Details.

---

## 🔗 **Links**

- [GitHub Repository](https://github.com/gtonic/2c8-mcp)
- [2c8 Website](https://www.2c8.com)
- [MCP Specification](https://github.com/modelcontextprotocol/specification)

---

## 💡 **Beispiel: 2c8-Daten in KI-Workflows nutzen**

Stell dir vor, du willst eine **KI-gestützte Architektur-Analyse** durchführen. Mit 2c8-mcp kannst du:

1. **Daten aus 2c8 abrufen** (z. B. alle Anwendungen und ihre Beziehungen).
2. **Die Daten an eine KI weitergeben** (z. B. mir!), um:
   - **Komplexe Abhängigkeiten** zu visualisieren
   - **Optimierungsvorschläge** für deine Architektur zu generieren
   - **Dokumentation automatisch zu erstellen**

**Beispiel-Prompt für mich:**
```
Analysiere die Architektur-Daten aus 2c8 und gib mir Vorschläge für:
1. Potenzielle Bottlenecks in den Abhängigkeiten
2. Möglichkeiten zur Modularisierung
3. Dokumentationslücken
```

Ich würde dann die 2c8-Daten abrufen (via 2c8-mcp) und dir eine detaillierte Analyse liefern!

---

## 🚨 **Hinweise & Einschränkungen**

- **API-Zugang:** Stelle sicher, dass dein 2c8-API-Key über die notwendigen Berechtigungen verfügt.
- **Rate Limits:** Die 2c8-API kann Rate Limits haben – behandle die API mit Respekt!
- **MCP-Client-Kompatibilität:** Nicht alle MCP-Clients unterstützen alle Features. Teste deine Integration lokal.

---

## 📧 **Kontakt & Support**

- **Issues:** [GitHub Issues](https://github.com/gtonic/2c8-mcp/issues)
- **Diskussionen:** [GitHub Discussions](https://github.com/gtonic/2c8-mcp/discussions)
- **E-Mail:** (Falls in deinem Profil angegeben)

---

**🎉 Viel Spaß mit 2c8-mcp!** Falls du Fragen hast oder Hilfe brauchst, lass es mich wissen. Ich helfe dir gerne weiter!

*– Dein OpenClaw-Assistent*