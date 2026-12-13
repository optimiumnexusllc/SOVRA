import { useEffect, useRef } from 'react'

const FOCUSABLES = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), ' +
  'textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

/** Fenêtre modale accessible (WCAG 2.1.2, 2.4.3) : le focus entre dans la fenêtre à l'ouverture, y reste
 * (Tab et Maj+Tab bouclent), Échap la ferme, et le focus revient sur l'élément qui l'avait ouverte. */
export function useDialog<T extends HTMLElement>(open: boolean, onClose: () => void) {
  const ref = useRef<T>(null)
  const fermer = useRef(onClose)
  fermer.current = onClose
  // Le déclencheur est relevé pendant le rendu d'ouverture : un champ autoFocus de la fenêtre prend le focus
  // dès la validation du rendu, avant tout effet — relevé dans l'effet, ce serait ce champ, pas le déclencheur.
  const declencheur = useRef<HTMLElement | null>(null)
  const etaitOuvert = useRef(false)
  if (open && !etaitOuvert.current) declencheur.current = document.activeElement as HTMLElement | null
  etaitOuvert.current = open
  useEffect(() => {
    if (!open) return
    const avant = declencheur.current
    const premier = () => ref.current?.querySelector<HTMLElement>('[autofocus], [data-autofocus]')
      || ref.current?.querySelector<HTMLElement>(FOCUSABLES) || ref.current
    // un champ déjà focalisé par autoFocus (React) dans la fenêtre garde le focus
    const t = setTimeout(() => { if (!ref.current?.contains(document.activeElement)) premier()?.focus() }, 0)
    const clavier = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.stopPropagation(); fermer.current(); return }
      if (e.key !== 'Tab' || !ref.current) return
      const els = Array.from(ref.current.querySelectorAll<HTMLElement>(FOCUSABLES)).filter(el => el.offsetParent !== null)
      if (!els.length) { e.preventDefault(); return }
      const [a, z] = [els[0], els[els.length - 1]]
      if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus() }
      else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus() }
    }
    document.addEventListener('keydown', clavier, true)
    return () => {
      clearTimeout(t)
      document.removeEventListener('keydown', clavier, true)
      if (avant && avant !== document.body && document.contains(avant)) avant.focus()
    }
  }, [open])
  return ref
}
