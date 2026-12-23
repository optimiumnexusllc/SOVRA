// Documentation interactive de l'API servie par la plateforme elle-même (aucun CDN externe) : les fichiers de
// swagger-ui-dist, figés par package-lock.json, sont copiés dans la console construite (../static/api-docs).
import { copyFileSync, mkdirSync } from 'node:fs'

const dest = new URL('../../static/api-docs/', import.meta.url)
mkdirSync(dest, { recursive: true })
for (const f of ['swagger-ui-bundle.js', 'swagger-ui.css']) {
  copyFileSync(new URL(`../node_modules/swagger-ui-dist/${f}`, import.meta.url), new URL(f, dest))
}
console.log('✓ documentation de l\'API : swagger-ui servi localement (static/api-docs)')
