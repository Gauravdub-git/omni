// Demo website. It listens on IPv6 localhost only, as recent dev servers often do.
const http = require('http')
const port = Number(process.argv[process.argv.indexOf('--port') + 1]) || 5710
const api = process.env.API_URL || 'http://127.0.0.1:8710'

setTimeout(() => {
  http
    .createServer(async (request, response) => {
      const reply = await fetch(api + '/orders').then((r) => r.json()).catch(() => null)
      response.setHeader('Content-Type', 'text/html; charset=utf-8')
      response.end(`<h1>Demo shop</h1><p>${reply ? `${reply.orders} orders today` : 'The API is not answering.'}</p>`)
      console.log(`\x1b[35mweb\x1b[0m ${request.method} ${request.url}`)
    })
    .listen(port, '::1', () => console.log(`\x1b[32mReady\x1b[0m at http://localhost:${port}`))
}, 1200)

process.on('SIGINT', () => {
  console.log('Website closed')
  process.exit(0)
})
