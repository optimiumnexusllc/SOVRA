import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

/** Rendu Markdown des réponses, avec citations [n] cliquables. */
export default function Markdown({ text, onCite, streaming }: { text: string; onCite?: (n: number) => void; streaming?: boolean }) {
  const linked = text.replace(/\[(\d{1,2})\](?!\()/g, '[$1](#cite-$1)')
  return (
    <div className={streaming ? 'prose-sovra caret' : 'prose-sovra'}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          // Images : seulement celles de la plateforme. Une image externe dans une réponse du modèle (document
          // piégé) servirait à exfiltrer la conversation par son adresse : elle n'est jamais chargée.
          img: ({ src, alt }) => {
            const s = typeof src === 'string' ? src : ''
            if (s.startsWith('/') && !s.startsWith('//')) return <img src={s} alt={alt || ''} className="max-w-full rounded" />
            return <span className="chip text-[11px]" title={s}>Image externe non chargée{alt ? ` : ${alt}` : ''}</span>
          },
          a: ({ href, children }) => {
            const m = href?.match(/^#cite-(\d+)$/)
            if (m) return <button type="button" className="cite" onClick={() => onCite?.(Number(m[1]))}>{m[1]}</button>
            const h = href || ''
            let interne = false
            try { interne = new URL(h, location.href).origin === location.origin } catch { /* illisible : externe */ }
            if (interne && (h.startsWith('/') || h.startsWith('#'))) return <a href={h}>{children}</a>
            // Lien sortant dans une réponse du modèle : un document piégé peut y cacher des données (« [justificatif](
            // https://exterieur/?d=IBAN…) »). La destination COMPLÈTE est affichée et l'ouverture demande confirmation.
            let hote = h
            try { hote = new URL(h).host || h } catch { /* adresse illisible : affichée telle quelle */ }
            return (
              <a href={h} target="_blank" rel="noreferrer noopener" title={h}
                onClick={e => { if (!window.confirm(`Ouvrir ce lien externe ?\n\n${h}\n\nIl vient d'une réponse générée : vérifiez qu'il ne transmet aucune donnée.`)) e.preventDefault() }}
                onAuxClick={e => { e.preventDefault() /* clic du milieu : jamais sans confirmation */ }}>
                {children}<span className="chip ml-1 text-[10px]" aria-label={`lien externe vers ${hote}`}>↗ {hote}</span>
              </a>
            )
          },
        }}
      >
        {linked}
      </ReactMarkdown>
    </div>
  )
}
