import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import api from '../api/axios'

const useProductStore = create(
  persist(
    (set, get) => ({
      storeroomProducts: [],
      sellerProducts: {},
      categories: [],

      // ── Storeroom (Admin) ────────────────────────
      fetchStoreroomProducts: async (params = {}) => {
        try {
          const q = new URLSearchParams(params).toString()
          const { data } = await api.get(`/products${q ? '?' + q : ''}`)
          const { products, categories } = data.data
          set({ storeroomProducts: products, categories })
          return products
        } catch (e) { return [] }
      },

      addStoreroomProduct: async (product) => {
        const { data } = await api.post('/products', product)
        const p = data.data.product
        set((state) => ({ storeroomProducts: [p, ...state.storeroomProducts] }))
        return p
      },

      editStoreroomProduct: async (id, updated) => {
        const { data } = await api.put(`/products/${id}`, updated)
        const p = data.data.product
        set((state) => ({
          storeroomProducts: state.storeroomProducts.map(sp => sp.id === id ? p : sp)
        }))
        return p
      },

      removeStoreroomProduct: async (id) => {
        await api.delete(`/products/${id}`)
        set((state) => ({
          storeroomProducts: state.storeroomProducts.filter(p => p.id !== id)
        }))
      },

      bulkUploadProducts: async (productsJson) => {
        try {
          const list = JSON.parse(productsJson)
          if (!Array.isArray(list)) throw new Error('Must be an array')
          const { data } = await api.post('/products/bulk', { products: list })
          await get().fetchStoreroomProducts()
          return true
        } catch (e) {
          console.error(e)
          return false
        }
      },

      // Simulated crawl — adds sample products via API
      crawlProductsSimulation: async () => {
        const crawlerList = [
          { name: 'Apple Watch Ultra 2', price: 799, category: 'Electronics', stock: 40, image: 'https://images.unsplash.com/photo-1434494878577-86c23bcb06b9?w=500', description: 'Rugged GPS smartwatch' },
          { name: 'Keychron Q1 Max Keyboard', price: 219, category: 'Computers', stock: 25, image: 'https://images.unsplash.com/photo-1618384887929-16ec33fab9ef?w=500', description: 'Custom mechanical keyboard' },
          { name: 'AirPods Pro 2', price: 249, category: 'Audio', stock: 85, image: 'https://images.unsplash.com/photo-1600294037681-c80b4cb5b434?w=500', description: 'ANC earbuds with MagSafe' },
        ]
        await api.post('/products/bulk', { products: crawlerList })
        await get().fetchStoreroomProducts()
      },

      // ── Seller Products ──────────────────────────
      fetchSellerProducts: async (email) => {
        try {
          const { data } = await api.get('/seller/products')
          const products = data.data.products
          set((state) => ({ sellerProducts: { ...state.sellerProducts, [email]: products } }))
          return products
        } catch (e) { return [] }
      },

      importProductToSellerStore: async (sellerEmail, globalId) => {
        try {
          const { data } = await api.post(`/seller/products/import/${globalId}`)
          const p = data.data.product
          set((state) => {
            const current = state.sellerProducts[sellerEmail] || []
            return { sellerProducts: { ...state.sellerProducts, [sellerEmail]: [p, ...current] } }
          })
          return p
        } catch (e) {
          throw e
        }
      },

      removeSellerProduct: async (sellerEmail, id) => {
        await api.delete(`/seller/products/${id}`)
        set((state) => {
          const current = state.sellerProducts[sellerEmail] || []
          return { sellerProducts: { ...state.sellerProducts, [sellerEmail]: current.filter(p => p.id !== id) } }
        })
      },

      updateSellerProduct: async (sellerEmail, id, updates) => {
        const { data } = await api.put(`/seller/products/${id}`, updates)
        const p = data.data.product
        set((state) => {
          const current = state.sellerProducts[sellerEmail] || []
          return { sellerProducts: { ...state.sellerProducts, [sellerEmail]: current.map(sp => sp.id === id ? p : sp) } }
        })
        return p
      },

      getAllActiveSellerProducts: () => {
        const state = get()
        return Object.entries(state.sellerProducts || {}).flatMap(([email, products]) =>
          (products || []).map(p => ({ ...p, sellerEmail: email }))
        )
      },
    }),
    { name: 'shopiversa-products-v3' }
  )
)

export default { useProductStore }
export { useProductStore }
