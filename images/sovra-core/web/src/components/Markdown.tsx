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
            return <a href={href} target="_blank" rel="noreferrer">{children}</a>
          },
        }}
      >
        {linked}
      </ReactMarkdown>
    </div>
  )
}
