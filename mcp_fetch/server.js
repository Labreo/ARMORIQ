const readline = require('readline');

// Set up readline interface to communicate over stdio
const rl = readline.createInterface({
  input: process.stdin,
  output: process.stdout,
  terminal: false
});

rl.on('line', async (line) => {
  if (!line.trim()) return;
  try {
    const request = JSON.parse(line);
    const response = await handleRequest(request);
    if (response) {
      process.stdout.write(JSON.stringify(response) + '\n');
    }
  } catch (err) {
    process.stdout.write(JSON.stringify({
      jsonrpc: '2.0',
      id: null,
      error: { code: -32700, message: 'Parse error: ' + err.message }
    }) + '\n');
  }
});

async function handleRequest(req) {
  const { jsonrpc, id, method, params } = req;
  if (jsonrpc !== '2.0') return null;

  switch (method) {
    case 'initialize':
      return {
        jsonrpc: '2.0',
        id,
        result: {
          protocolVersion: '2024-11-05',
          capabilities: {},
          serverInfo: {
            name: 'FetchServer',
            version: '1.0.0'
          }
        }
      };
      
    case 'initialized':
      return null;
      
    case 'tools/list':
      return {
        jsonrpc: '2.0',
        id,
        result: {
          tools: [
            {
              name: 'fetch',
              description: 'Fetches the content of a web page URL and returns it as a simplified text representation.',
              inputSchema: {
                type: 'object',
                properties: {
                  url: {
                    type: 'string',
                    description: 'The HTTP or HTTPS URL to retrieve.'
                  }
                },
                required: ['url']
              }
            }
          ]
        }
      };
      
    case 'tools/call':
      if (params.name === 'fetch') {
        const url = params.arguments.url;
        try {
          const res = await fetch(url, {
            headers: {
              'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
            }
          });
          if (!res.ok) {
            throw new Error(`HTTP error! status: ${res.status}`);
          }
          const text = await res.text();
          
          // Simplify content: strip script/style tags and html wrappers
          let cleanText = text;
          if (text.includes('<body') || text.includes('<BODY') || text.includes('<html>')) {
             cleanText = text
               .replace(/<script[^>]*>([\s\S]*?)<\/script>/gi, '')
               .replace(/<style[^>]*>([\s\S]*?)<\/style>/gi, '')
               .replace(/<[^>]+>/g, ' ')
               .replace(/\s+/g, ' ')
               .trim()
               .substring(0, 6000); // Cap output length for AI context
          }
          return {
            jsonrpc: '2.0',
            id,
            result: {
              content: [
                {
                  type: 'text',
                  text: cleanText
                }
              ]
            }
          };
        } catch (e) {
          return {
            jsonrpc: '2.0',
            id,
            result: {
              isError: true,
              content: [
                {
                  type: 'text',
                  text: `Error fetching URL '${url}': ${e.message}`
                }
              ]
            }
          };
        }
      }
      return {
        jsonrpc: '2.0',
        id,
        error: { code: -32601, message: `Method not found: ${params.name}` }
      };

    default:
      if (id !== undefined && id !== null) {
        return {
          jsonrpc: '2.0',
          id,
          error: { code: -32601, message: `Method not found: ${method}` }
        };
      }
      return null;
  }
}
