# AEGIS — Presidio Analyzer avec reconnaissance des entités nommées en FRANÇAIS (spaCy fr_core_news_lg)
# L'image officielle lit ANALYZER_CONF_FILE et NLP_CONF_FILE (app.py) et s'exécute sous l'utilisateur
# « presidio » : l'installation du modèle se fait en root, puis on revient à l'utilisateur non privilégié.
ARG BASE_IMAGE=mcr.microsoft.com/presidio-analyzer:latest
FROM ${BASE_IMAGE}
USER root
RUN python -m spacy download fr_core_news_lg
COPY --chown=presidio:presidio nlp.yaml analyzer.yaml recognizers.yaml /app/sovra/
# Liste des suffixes de domaines (reconnaissance des URL) figée dans l'image : aucun appel à publicsuffix.org
# en fonctionnement (site isolé, souveraineté)
ENV TLDEXTRACT_CACHE=/app/sovra/tld
RUN python -c "import tldextract; tldextract.extract('banque.example.com')" && chown -R presidio:presidio /app/sovra/tld
USER presidio
ENV NLP_CONF_FILE=/app/sovra/nlp.yaml \
    ANALYZER_CONF_FILE=/app/sovra/analyzer.yaml \
    RECOGNIZER_REGISTRY_CONF_FILE=/app/sovra/recognizers.yaml
