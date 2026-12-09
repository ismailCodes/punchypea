import { defineConfig } from 'vitepress'

export default defineConfig({
  lang: 'en-US',
  title: 'PunchyPea',
  description:
    'Documentation for PunchyPea: open-source, self-hosted Visual Canvas, 11-platform social publishing, client approvals, and a 58-tool MCP server.',
  base: '/docs/',
  cleanUrls: true,
  lastUpdated: true,

  head: [
    ['link', { rel: 'icon', href: '/docs/favicon.ico', sizes: 'any' }],
    ['link', { rel: 'icon', type: 'image/svg+xml', href: '/docs/favicon.svg' }],
    ['link', { rel: 'icon', type: 'image/png', sizes: '96x96', href: '/docs/favicon-96x96.png' }],
    ['link', { rel: 'apple-touch-icon', sizes: '180x180', href: '/docs/apple-touch-icon.png' }],
    ['meta', { name: 'theme-color', content: '#1f1f1f' }],
    ['meta', { property: 'og:type', content: 'website' }],
    ['meta', { property: 'og:site_name', content: 'PunchyPea Docs' }],
    [
      'meta',
      {
        property: 'og:title',
        content: 'PunchyPea Docs | Visual Canvas, Social Publishing & MCP'
      }
    ],
    [
      'meta',
      {
        property: 'og:description',
        content:
          'Self-hosted shoot moodboards, shot reference clipping, Ideas Kanban, 11-platform direct APIs, passwordless client approvals, and a 58-tool MCP 2025-03-26 server.'
      }
    ]
  ],

  themeConfig: {
    logo: '/logo.svg',
    siteTitle: 'PunchyPea',

    nav: [
      { text: 'Guide', link: '/guide/', activeMatch: '^/guide/(?!visual-canvas|mcp-and-ai-studio)' },
      { text: 'Visual Canvas', link: '/guide/visual-canvas' },
      { text: 'MCP & AI Studio', link: '/guide/mcp-and-ai-studio' },
      { text: 'Self-Hosting', link: '/technical/docker-quickstart', activeMatch: '^/technical/' },
      {
        text: 'Website ↗',
        link: 'https://punchypea.doublebr.me',
        noIcon: true
      },
      {
        text: 'GitHub ↗',
        link: 'https://github.com/ismailCodes/punchypea',
        noIcon: true
      }
    ],

    sidebar: [
      {
        text: 'Usage Guide',
        collapsed: false,
        items: [
          { text: 'How PunchyPea Works', link: '/guide/' },
          { text: 'Workspaces & Roles', link: '/guide/workspaces-and-roles' },
          { text: 'Ideas Board & Reader', link: '/guide/ideas-and-reader' },
          { text: 'Visual Canvas & Shot Studio', link: '/guide/visual-canvas' },
          { text: 'Composer & Media Library', link: '/guide/composer-and-media' },
          { text: 'Calendar & YouTube Sync', link: '/guide/calendar-and-youtube-sync' },
          { text: 'Cross-Channel Analytics', link: '/guide/analytics' },
          { text: 'Inbox & Client Approvals', link: '/guide/inbox-and-approvals' },
          { text: 'Integrations & Workflows', link: '/guide/integrations-and-workflows' },
          { text: 'MCP & AI Studio', link: '/guide/mcp-and-ai-studio' }
        ]
      },
      {
        text: 'Technical & Self-Hosting',
        collapsed: false,
        items: [
          { text: 'System Requirements', link: '/technical/requirements' },
          { text: 'Docker Compose Quickstart', link: '/technical/docker-quickstart' },
          { text: 'Environment Reference', link: '/technical/environment-reference' },
          { text: 'Platform OAuth Setup', link: '/technical/providers-oauth' },
          { text: 'REST API & MCP Reference', link: '/technical/api-and-mcp-reference' },
          { text: 'Architecture & Contributing', link: '/technical/architecture-and-contributing' }
        ]
      }
    ],

    search: {
      provider: 'local'
    },

    outline: {
      level: [2, 3],
      label: 'On this page'
    },

    editLink: {
      pattern: 'https://github.com/ismailCodes/punchypea/edit/main/docs-site/:path',
      text: 'Edit this page on GitHub'
    },

    socialLinks: [{ icon: 'github', link: 'https://github.com/ismailCodes/punchypea' }],

    footer: {
      message: 'Released under the GNU AGPL-3.0 License · Community fork of BrightBean Studio.',
      copyright: 'PunchyPea · Self-hosted creative production & social publishing studio'
    }
  }
})
