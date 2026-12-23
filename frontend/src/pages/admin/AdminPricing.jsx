import { useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Switch } from '@/components/ui/switch';
import { Textarea } from '@/components/ui/textarea';
import { Car, PencilSimple, Plus, Trash } from '@phosphor-icons/react';
import API_URL from '@/config';
import WaitingRulesEditor from '@/components/WaitingRulesEditor';
import { parseApiError } from '@/utils/apiErrors';
import {
  getCategoryDisplayName,
  getVehicleCategoryDisplayName,
  getVehicleCategoryImageUrl,
  getOrderedDispositionCategoryNames,
} from '@/utils/vehicleCategories';

const DISPOSITION_DURATIONS = [1, 2, 3, 4, 6, 8, 10, 12];

const AdminPricing = () => {
  const [activeTab, setActiveTab] = useState('categories');

  // --- Tab 1: Vehicle categories ---
  const [categories, setCategories] = useState([]);
  const [loading, setLoading] = useState(true);
  const [isOpen, setIsOpen] = useState(false);
  const [editingCategory, setEditingCategory] = useState(null);
  const [formData, setFormData] = useState({
    name: '',
    display_name: '',
    description: '',
    price_per_km: '',
    min_fare: '',
    image_url: '',
    max_passengers: '',
    max_luggage: '',
    order: 0
  });
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [uploadingImage, setUploadingImage] = useState(false);
  const [selectedImageFile, setSelectedImageFile] = useState(null);
  const [imagePreviewUrl, setImagePreviewUrl] = useState('');

  // --- Tab 2: Mise à disposition ---
  const [dispRates, setDispRates] = useState([]);
  const [dispLoading, setDispLoading] = useState(false);
  const [dispDialogOpen, setDispDialogOpen] = useState(false);
  const [dispDialogCategory, setDispDialogCategory] = useState('');
  const [dispForm, setDispForm] = useState({ duration_hours: '1', price: '' });
  const [dispEditId, setDispEditId] = useState(null);
  const [dispSubmitting, setDispSubmitting] = useState(false);

  // --- Tab 3: Landing pages ---
  const [landingPages, setLandingPages] = useState([]);
  const [landingKey, setLandingKey] = useState('paris');
  const [landingDraft, setLandingDraft] = useState(null);
  const [landingSubmitting, setLandingSubmitting] = useState(false);
  const [landingError, setLandingError] = useState('');

  useEffect(() => {
    fetchCategories();
    fetchDispRates();
    axios.get(`${API_URL}/api/landing-pages`)
      .then((response) => {
        setLandingPages(response.data);
        setLandingDraft(response.data.find((page) => page.key === 'paris') || null);
      })
      .catch((fetchError) => {
        setLandingError(parseApiError(fetchError, 'Impossible de charger les landing pages.'));
      });
  }, []);

  const fetchCategories = async () => {
    try {
      const response = await axios.get(`${API_URL}/api/admin/vehicle-categories`, { withCredentials: true });
      setCategories(response.data);
    } catch (error) {
      console.error('Error:', error);
    } finally {
      setLoading(false);
    }
  };

  const fetchDispRates = async () => {
    setDispLoading(true);
    try {
      const response = await axios.get(`${API_URL}/api/admin/disposition-rates`, { withCredentials: true });
      setDispRates(response.data);
    } catch (error) {
      console.error('Error:', error);
    } finally {
      setDispLoading(false);
    }
  };

  const openCreateDialog = () => {
    setEditingCategory(null);
    setFormData({
      name: '',
      display_name: '',
      description: '',
      price_per_km: '',
      min_fare: '',
      image_url: '',
      max_passengers: '',
      max_luggage: '',
      order: categories.length,
    });
    setSelectedImageFile(null);
    setImagePreviewUrl('');
    setError('');
    setIsOpen(true);
  };

  const openEditDialog = (category) => {
    setEditingCategory(category);
    setFormData({
      name: category.name,
      display_name: category.display_name || getCategoryDisplayName(category.name),
      description: category.description,
      price_per_km: category.price_per_km.toString(),
      min_fare: category.min_fare.toString(),
      image_url: category.image_url || '',
      max_passengers: category.max_passengers ?? '',
      max_luggage: category.max_luggage ?? '',
      order: category.order
    });
    setSelectedImageFile(null);
    setImagePreviewUrl(category.image_url || '');
    setError('');
    setIsOpen(true);
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setSubmitting(true);

    let uploadedImageUrl = formData.image_url || null;
    let createdUpload = null;
    if (selectedImageFile) {
      setUploadingImage(true);
      const imageData = new FormData();
      imageData.append('file', selectedImageFile);
      try {
        const response = await axios.post(
          `${API_URL}/api/admin/vehicle-categories/images`,
          imageData,
          { withCredentials: true }
        );
        uploadedImageUrl = response.data.url;
        createdUpload = response.data.url;
      } catch (uploadError) {
        setError(parseApiError(uploadError, 'Impossible d’importer cette image.'));
        setSubmitting(false);
        setUploadingImage(false);
        return;
      } finally {
        setUploadingImage(false);
      }
    }

    const payload = {
      name: formData.name,
      display_name: formData.display_name.trim() || null,
      description: formData.description,
      price_per_km: parseFloat(formData.price_per_km),
      min_fare: parseFloat(formData.min_fare),
      image_url: uploadedImageUrl,
      max_passengers: parseInt(formData.max_passengers, 10),
      max_luggage: parseInt(formData.max_luggage, 10),
      order: parseInt(formData.order)
    };

    try {
      if (editingCategory) {
        await axios.put(
          `${API_URL}/api/admin/vehicle-categories/${editingCategory.id}`,
          payload,
          { withCredentials: true }
        );
      } else {
        await axios.post(`${API_URL}/api/admin/vehicle-categories`, payload, { withCredentials: true });
      }
      if (imagePreviewUrl.startsWith('blob:')) URL.revokeObjectURL(imagePreviewUrl);
      setIsOpen(false);
      setSelectedImageFile(null);
      setImagePreviewUrl('');
      fetchCategories();
    } catch (err) {
      if (createdUpload) {
        await axios.delete(`${API_URL}/api/admin/vehicle-categories/images`, {
          data: { url: createdUpload },
          withCredentials: true,
        }).catch((cleanupError) => console.error('Image cleanup failed:', cleanupError));
      }
      setError(parseApiError(err, 'Erreur'));
    } finally {
      setSubmitting(false);
    }
  };

  const handleImageUpload = async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;

    setError('');
    if (imagePreviewUrl.startsWith('blob:')) URL.revokeObjectURL(imagePreviewUrl);
    setSelectedImageFile(file);
    setImagePreviewUrl(URL.createObjectURL(file));
  };

  const handleCategoryDialogOpenChange = (open) => {
    if (!open && imagePreviewUrl.startsWith('blob:')) {
      URL.revokeObjectURL(imagePreviewUrl);
    }
    setIsOpen(open);
  };

  const selectLandingPage = (key) => {
    setLandingKey(key);
    const selected = landingPages.find((page) => page.key === key);
    setLandingDraft(selected
      ? {
        ...selected,
        price_cards: selected.price_cards.map((card) => ({ ...card })),
        fleet_cards: (selected.fleet_cards || []).map((card) => ({ ...card })),
      }
      : null);
    setLandingError('');
  };

  const updateLandingCard = (index, field, value) => {
    setLandingDraft((current) => ({
      ...current,
      price_cards: current.price_cards.map((card, cardIndex) => (
        cardIndex === index ? { ...card, [field]: value } : card
      )),
    }));
  };

  const updateLandingFleetCard = (index, field, value) => {
    setLandingDraft((current) => {
      const nextCards = current.fleet_cards.map((card, cardIndex) => (
        cardIndex === index ? { ...card, [field]: value } : card
      ));
      if (field === 'price') {
        const prestige = nextCards.find((card) => card.key === 'Luxe');
        const prestigeSuv = nextCards.find((card) => card.key === 'Berline');
        if (prestige && prestigeSuv) {
          prestigeSuv.price = prestige.price;
        }
      }
      return { ...current, fleet_cards: nextCards };
    });
  };

  const saveLandingPage = async () => {
    setLandingError('');
    setLandingSubmitting(true);
    try {
      const response = await axios.put(
        `${API_URL}/api/admin/landing-pages/${landingKey}`,
        landingDraft,
        { withCredentials: true }
      );
      const refreshed = await axios.get(`${API_URL}/api/landing-pages`);
      setLandingPages(Array.isArray(refreshed.data) ? refreshed.data : [response.data]);
      setLandingDraft(response.data);
    } catch (saveError) {
      setLandingError(parseApiError(saveError, 'Impossible d’enregistrer les prix.'));
    } finally {
      setLandingSubmitting(false);
    }
  };

  const toggleActive = async (category) => {
    try {
      await axios.put(
        `${API_URL}/api/admin/vehicle-categories/${category.id}`,
        { is_active: !category.is_active },
        { withCredentials: true }
      );
      fetchCategories();
    } catch (error) {
      console.error('Error:', error);
    }
  };

  const deleteCategory = async (id) => {
    if (!window.confirm('Supprimer cette catégorie ?')) return;
    try {
      await axios.delete(`${API_URL}/api/admin/vehicle-categories/${id}`, { withCredentials: true });
      fetchCategories();
    } catch (error) {
      console.error('Error:', error);
    }
  };

  const openDispDialog = (categoryName, rate = null) => {
    setDispDialogCategory(categoryName);
    if (rate) {
      setDispEditId(rate.id);
      setDispForm({ duration_hours: String(rate.duration_hours), price: String(rate.price) });
    } else {
      setDispEditId(null);
      setDispForm({ duration_hours: '1', price: '' });
    }
    setDispDialogOpen(true);
  };

  const handleDispSubmit = async () => {
    setDispSubmitting(true);
    try {
      const payload = {
        vehicle_category_name: dispDialogCategory,
        duration_hours: parseFloat(dispForm.duration_hours),
        price: parseFloat(dispForm.price),
        is_active: true,
      };
      if (dispEditId) {
        await axios.put(`${API_URL}/api/admin/disposition-rates/${dispEditId}`, payload, { withCredentials: true });
      } else {
        await axios.post(`${API_URL}/api/admin/disposition-rates`, payload, { withCredentials: true });
      }
      setDispDialogOpen(false);
      fetchDispRates();
    } catch (error) {
      console.error('Error:', error);
    } finally {
      setDispSubmitting(false);
    }
  };

  const deleteDispRate = async (id) => {
    if (!window.confirm('Supprimer ce tarif ?')) return;
    try {
      await axios.delete(`${API_URL}/api/admin/disposition-rates/${id}`, { withCredentials: true });
      fetchDispRates();
    } catch (error) {
      console.error('Error:', error);
    }
  };

  const categoriesByName = useMemo(
    () =>
      categories.reduce((acc, category) => {
        if (category?.name) {
          acc[category.name] = category;
        }
        return acc;
      }, {}),
    [categories]
  );

  const DISP_CATEGORIES = useMemo(
    () => getOrderedDispositionCategoryNames(categories),
    [categories]
  );

  return (
    <div className="bg-[#0A0A0A] text-white min-h-full">
      <WaitingRulesEditor />
      {/* Tab buttons */}
      <div className="flex gap-2 mb-6">
        <button
          onClick={() => setActiveTab('categories')}
          className={`px-5 py-2 rounded-lg text-sm font-medium transition-all ${activeTab === 'categories' ? 'bg-[#D4AF37] text-[#0A0A0A]' : 'bg-[#1E1E1E] text-[#A1A1AA] hover:bg-white/10'}`}
        >
          🚗 Gammes de véhicules
        </button>
        <button
          onClick={() => setActiveTab('disposition')}
          className={`px-5 py-2 rounded-lg text-sm font-medium transition-all ${activeTab === 'disposition' ? 'bg-[#D4AF37] text-[#0A0A0A]' : 'bg-[#1E1E1E] text-[#A1A1AA] hover:bg-white/10'}`}
        >
          ⏱️ Mise à Disposition
        </button>
        <button
          onClick={() => setActiveTab('landings')}
          className={`px-5 py-2 rounded-lg text-sm font-medium transition-all ${activeTab === 'landings' ? 'bg-[#D4AF37] text-[#0A0A0A]' : 'bg-[#1E1E1E] text-[#A1A1AA] hover:bg-white/10'}`}
        >
          🏷️ Landing pages
        </button>
      </div>

      {/* Tab 1: Vehicle categories */}
      {activeTab === 'categories' && (
        <>
          <div className="flex justify-between items-center mb-6">
            <p className="text-[#A1A1AA]">{categories.length} catégorie(s) de véhicules</p>
            <Dialog open={isOpen} onOpenChange={handleCategoryDialogOpenChange}>
              <DialogTrigger asChild>
                <Button
                  onClick={openCreateDialog}
                  className="bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]"
                  data-testid="add-category-btn"
                >
                  <Plus size={18} className="mr-2" />Ajouter
                </Button>
              </DialogTrigger>
              <DialogContent className="bg-[#141414] border-white/10 max-w-lg">
                <DialogHeader>
                  <DialogTitle className="text-[#D4AF37]">
                    {editingCategory ? 'Modifier la catégorie' : 'Nouvelle catégorie'}
                  </DialogTitle>
                </DialogHeader>
                {error && (
                  <div className="bg-red-500/10 border border-red-500/50 text-red-400 px-4 py-2 rounded-lg text-sm">
                    {error}
                  </div>
                )}
                <form onSubmit={handleSubmit} className="space-y-4">
                  <div>
                    <Label className="text-[#A1A1AA]">Identifiant technique</Label>
                    <Input
                      value={formData.name}
                      onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                      required
                      disabled={Boolean(editingCategory)}
                      className="bg-[#1E1E1E] border-white/10"
                      placeholder="Ex: Berline, Van, Luxe"
                    />
                  </div>
                  <div>
                    <Label className="text-[#A1A1AA]">Titre affiché</Label>
                    <Input
                      value={formData.display_name}
                      onChange={(e) => setFormData({ ...formData, display_name: e.target.value })}
                      required
                      className="bg-[#1E1E1E] border-white/10"
                      placeholder="Ex: Comfort Classique"
                    />
                  </div>
                  <div>
                    <Label className="text-[#A1A1AA]">Description</Label>
                    <Textarea
                      value={formData.description}
                      onChange={(e) => setFormData({ ...formData, description: e.target.value })}
                      required
                      className="bg-[#1E1E1E] border-white/10"
                      placeholder="Description de la gamme..."
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-4">
                    <div>
                      <Label className="text-[#A1A1AA]">Prix par km (€)</Label>
                      <Input
                        type="number"
                        step="0.01"
                        min="0"
                        value={formData.price_per_km}
                        onChange={(e) => setFormData({ ...formData, price_per_km: e.target.value })}
                        required
                        className="bg-[#1E1E1E] border-white/10"
                        placeholder="2.50"
                      />
                    </div>
                    <div>
                      <Label className="text-[#A1A1AA]">Tarif minimum (€)</Label>
                      <Input
                        type="number"
                        step="0.01"
                        min="0"
                        value={formData.min_fare}
                        onChange={(e) => setFormData({ ...formData, min_fare: e.target.value })}
                        required
                        className="bg-[#1E1E1E] border-white/10"
                        placeholder="25.00"
                      />
                    </div>
                  </div>
                  <div>
                    <Label className="text-[#A1A1AA]">Image de la gamme</Label>
                    <Input
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      onChange={handleImageUpload}
                      disabled={uploadingImage}
                      className="bg-[#1E1E1E] border-white/10 mt-1 file:text-[#C7B588]"
                    />
                    {selectedImageFile && (
                      <p className="mt-1 text-xs text-[#A1A1AA]">Image prête à être importée lors de l’enregistrement.</p>
                    )}
                    <Label className="mt-3 block text-[#A1A1AA]">Ou URL existante (optionnel)</Label>
                    <Input
                      value={formData.image_url}
                      onChange={(e) => {
                        setSelectedImageFile(null);
                        setImagePreviewUrl(e.target.value);
                        setFormData({ ...formData, image_url: e.target.value });
                      }}
                      className="bg-[#1E1E1E] border-white/10"
                      placeholder="https://..."
                    />
                    {(imagePreviewUrl || formData.image_url) && (
                      <img
                        src={imagePreviewUrl || formData.image_url}
                        alt="Aperçu de la gamme"
                        className="mt-3 h-32 w-full rounded-lg object-cover"
                      />
                    )}
                  </div>
                  <div className="grid grid-cols-2 gap-4">
                    <div>
                      <Label className="text-[#A1A1AA]">Nombre de passagers</Label>
                      <Input
                        type="number"
                        min="1"
                        step="1"
                        value={formData.max_passengers}
                        onChange={(e) => setFormData({ ...formData, max_passengers: e.target.value })}
                        required
                        className="bg-[#1E1E1E] border-white/10"
                      />
                    </div>
                    <div>
                      <Label className="text-[#A1A1AA]">Nombre de valises</Label>
                      <Input
                        type="number"
                        min="0"
                        step="1"
                        value={formData.max_luggage}
                        onChange={(e) => setFormData({ ...formData, max_luggage: e.target.value })}
                        required
                        className="bg-[#1E1E1E] border-white/10"
                      />
                    </div>
                  </div>
                  <div>
                    <Label className="text-[#A1A1AA]">Ordre d'affichage</Label>
                    <Input
                      type="number"
                      value={formData.order}
                      onChange={(e) => setFormData({ ...formData, order: e.target.value })}
                      className="bg-[#1E1E1E] border-white/10"
                    />
                  </div>
                  <Button
                    type="submit"
                    disabled={submitting}
                    className="w-full bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]"
                  >
                    {submitting ? 'Enregistrement...' : editingCategory ? 'Modifier' : 'Créer'}
                  </Button>
                </form>
              </DialogContent>
            </Dialog>
          </div>

          {loading ? (
            <div className="text-center py-12 text-[#A1A1AA]">Chargement...</div>
          ) : categories.length === 0 ? (
            <div className="glass rounded-xl p-12 text-center">
              <Car size={48} className="text-[#A1A1AA] mx-auto mb-4" />
              <p className="text-[#A1A1AA]">Aucune catégorie</p>
            </div>
          ) : (
            <div className="grid md:grid-cols-2 lg:grid-cols-4 gap-4" data-testid="categories-list">
              {categories.map((category) => (
                <div
                  key={category.id}
                  className={`glass rounded-xl overflow-hidden ${!category.is_active ? 'opacity-60' : ''}`}
                >
                  <div className="h-48 overflow-hidden">
                    <img
                      src={getVehicleCategoryImageUrl(category.name, category.image_url)}
                      alt={getVehicleCategoryDisplayName(category)}
                      className="w-full h-full object-cover"
                    />
                  </div>
                  <div className="p-6">
                    <div className="flex justify-between items-start mb-4">
                      <div>
                        <h3 className="font-bold text-xl">{getVehicleCategoryDisplayName(category)}</h3>
                        <p className="text-sm text-[#A1A1AA] mt-1">{category.description}</p>
                      </div>
                      <div className="flex items-center gap-2">
                        <Switch
                          checked={category.is_active}
                          onCheckedChange={() => toggleActive(category)}
                          className="data-[state=checked]:bg-green-500"
                        />
                      </div>
                    </div>

                    <div className="grid grid-cols-2 gap-2 mb-4">
                      <div className="bg-[#1E1E1E] rounded-lg p-3">
                        <p className="text-xs text-[#A1A1AA] uppercase mb-1">Prix / km</p>
                        <p className="text-lg font-bold text-[#D4AF37]">{category.price_per_km.toFixed(2)}€</p>
                      </div>
                      <div className="bg-[#1E1E1E] rounded-lg p-3">
                        <p className="text-xs text-[#A1A1AA] uppercase mb-1">Tarif min.</p>
                        <p className="text-lg font-bold text-[#D4AF37]">{category.min_fare.toFixed(2)}€</p>
                      </div>
                    </div>

                    <div className="flex gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => openEditDialog(category)}
                        className="flex-1 border-white/10 hover:bg-white/10"
                      >
                        <PencilSimple size={16} className="mr-2" />Modifier
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={() => deleteCategory(category.id)}
                        className="text-red-400 hover:bg-red-500/10"
                      >
                        <Trash size={18} />
                      </Button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      {/* Tab 2: Mise à disposition */}
      {activeTab === 'disposition' && (
        <div>
          {dispLoading ? (
            <div className="text-center py-12 text-[#A1A1AA]">Chargement...</div>
          ) : (
            <div className="grid md:grid-cols-2 lg:grid-cols-4 gap-6">
              {DISP_CATEGORIES.map((catName) => {
                const rates = dispRates.filter((r) => r.vehicle_category_name === catName).sort((a, b) => a.duration_hours - b.duration_hours);
                return (
                  <div key={catName} className="glass rounded-xl overflow-hidden">
                    <div className="h-36 overflow-hidden">
                      <img
                        src={getVehicleCategoryImageUrl(catName, categoriesByName[catName]?.image_url)}
                        alt={getCategoryDisplayName(catName)}
                        className="w-full h-full object-cover"
                      />
                    </div>
                    <div className="p-4">
                      <h3 className="font-bold text-lg mb-3">{getCategoryDisplayName(catName)}</h3>
                      {rates.length === 0 ? (
                        <p className="text-xs text-[#A1A1AA] mb-3">Aucun tarif</p>
                      ) : (
                        <table className="w-full text-sm mb-3">
                          <thead>
                            <tr className="text-[#A1A1AA] text-xs">
                              <th className="text-left pb-1">Durée</th>
                              <th className="text-left pb-1">Montant / h</th>
                              <th className="pb-1"></th>
                            </tr>
                          </thead>
                          <tbody>
                            {rates.map((rate) => (
                              <tr key={rate.id} className="border-t border-white/5">
                                <td className="py-1">{rate.duration_hours}h</td>
                                <td className="py-1 text-[#D4AF37]">{rate.price.toFixed(2)} €/h</td>
                                <td className="py-1 flex gap-1 justify-end">
                                  <button onClick={() => openDispDialog(catName, rate)} className="text-[#D4AF37] hover:text-[#F0C74A] p-1">
                                    <PencilSimple size={14} />
                                  </button>
                                  <button onClick={() => deleteDispRate(rate.id)} className="text-red-400 hover:text-red-300 p-1">
                                    <Trash size={14} />
                                  </button>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      )}
                      <Button
                        size="sm"
                        onClick={() => openDispDialog(catName)}
                        className="w-full bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]"
                      >
                        <Plus size={14} className="mr-1" />Ajouter un tarif
                      </Button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {activeTab === 'landings' && (
        <div className="glass max-w-5xl rounded-xl p-6">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
            <div>
              <h2 className="text-xl font-bold">Prix des landing pages</h2>
              <p className="mt-1 text-sm text-[#A1A1AA]">Ces montants sont affichés sur la landing page et utilisés pour le calcul de réservation.</p>
            </div>
            <div className="w-full sm:w-64">
              <Label className="text-[#A1A1AA]">Page</Label>
              <Select value={landingKey} onValueChange={selectLandingPage}>
                <SelectTrigger className="mt-1 bg-[#1E1E1E] border-white/10">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1E1E1E] border-white/10">
                  <SelectItem value="paris">VTC Paris</SelectItem>
                  <SelectItem value="airport">VTC Aéroport</SelectItem>
                  <SelectItem value="disneyland">VTC Disneyland</SelectItem>
                  <SelectItem value="luxe">Chauffeur privé luxe</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          {landingError && (
            <div className="mt-4 rounded-lg border border-red-500/50 bg-red-500/10 px-4 py-2 text-sm text-red-400">
              {landingError}
            </div>
          )}

          {landingDraft && (
            <div className="mt-6 space-y-5">
              <div>
                <Label className="text-[#A1A1AA]">Titre avec « à partir de »</Label>
                <Input
                  value={landingDraft.highlighted_title}
                  onChange={(e) => setLandingDraft({ ...landingDraft, highlighted_title: e.target.value })}
                  className="mt-1 bg-[#1E1E1E] border-white/10"
                />
              </div>
              <div>
                <Label className="text-[#A1A1AA]">Description principale</Label>
                <Textarea
                  value={landingDraft.description}
                  onChange={(e) => setLandingDraft({ ...landingDraft, description: e.target.value })}
                  className="mt-1 bg-[#1E1E1E] border-white/10"
                />
              </div>

              <div className="grid gap-4 md:grid-cols-3">
                {landingDraft.price_cards.map((card, index) => (
                  <div key={`${landingKey}-${index}`} className="rounded-xl border border-white/10 bg-[#111] p-4">
                    <p className="mb-3 font-semibold text-[#D4AF37]">Carte {index + 1}</p>
                    <div className="space-y-3">
                      <div>
                        <Label className="text-[#A1A1AA]">Trajet</Label>
                        <Input value={card.route} onChange={(e) => updateLandingCard(index, 'route', e.target.value)} className="mt-1 bg-[#1E1E1E] border-white/10" />
                      </div>
                      <div>
                        <Label className="text-[#A1A1AA]">Prix affiché</Label>
                        <Input value={card.price} onChange={(e) => updateLandingCard(index, 'price', e.target.value)} className="mt-1 bg-[#1E1E1E] border-white/10" />
                      </div>
                      <div>
                        <Label className="text-[#A1A1AA]">Texte secondaire</Label>
                        <Input value={card.detail} onChange={(e) => updateLandingCard(index, 'detail', e.target.value)} className="mt-1 bg-[#1E1E1E] border-white/10" />
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              {landingKey === 'luxe' && landingDraft.fleet_cards?.length === 4 && (
                <div className="space-y-4 border-t border-white/10 pt-6">
                  <div>
                    <h3 className="text-lg font-semibold text-[#D4AF37]">Textes des quatre gammes</h3>
                    <p className="mt-1 text-sm text-[#A1A1AA]">
                      Modifiez uniquement le nom, les capacités, la description et le texte « à partir de ».
                    </p>
                  </div>
                  <div className="grid gap-4 md:grid-cols-2">
                    {landingDraft.fleet_cards.map((card, index) => (
                      <div key={card.key} className="rounded-xl border border-white/10 bg-[#111] p-4">
                        <p className="mb-3 font-semibold text-[#D4AF37]">{card.name}</p>
                        <div className="space-y-3">
                          <div>
                            <Label>Nom affiché</Label>
                            <Input
                              value={card.name}
                              onChange={(event) => updateLandingFleetCard(index, 'name', event.target.value)}
                              className="mt-1 bg-[#1E1E1E] border-white/10"
                            />
                          </div>
                          <div>
                            <Label>Passagers / bagages</Label>
                            <Input
                              value={card.details}
                              onChange={(event) => updateLandingFleetCard(index, 'details', event.target.value)}
                              className="mt-1 bg-[#1E1E1E] border-white/10"
                            />
                          </div>
                          <div>
                            <Label>Description</Label>
                            <Textarea
                              value={card.description}
                              onChange={(event) => updateLandingFleetCard(index, 'description', event.target.value)}
                              className="mt-1 bg-[#1E1E1E] border-white/10"
                            />
                          </div>
                          <div>
                            <Label>Prix d’accroche</Label>
                            <Input
                              value={card.price}
                              disabled={card.key === 'Berline'}
                              onChange={(event) => updateLandingFleetCard(index, 'price', event.target.value)}
                              className="mt-1 bg-[#1E1E1E] border-white/10"
                            />
                            {card.key === 'Berline' && (
                              <p className="mt-1 text-xs text-[#A1A1AA]">Lié au prix de Prestige.</p>
                            )}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div className="grid gap-4 md:grid-cols-2">
                <div>
                  <Label className="text-[#A1A1AA]">Titre Google</Label>
                  <Input value={landingDraft.seo_title} onChange={(e) => setLandingDraft({ ...landingDraft, seo_title: e.target.value })} className="mt-1 bg-[#1E1E1E] border-white/10" />
                </div>
                <div>
                  <Label className="text-[#A1A1AA]">Description Google</Label>
                  <Textarea value={landingDraft.seo_description} onChange={(e) => setLandingDraft({ ...landingDraft, seo_description: e.target.value })} className="mt-1 bg-[#1E1E1E] border-white/10" />
                </div>
              </div>

              <Button onClick={saveLandingPage} disabled={landingSubmitting} className="bg-[#D4AF37] text-[#0A0A0A] hover:bg-[#F0C74A]">
                {landingSubmitting ? 'Enregistrement...' : 'Enregistrer cette landing page'}
              </Button>
            </div>
          )}
        </div>
      )}

      {/* Dialog: Add/Edit disposition rate */}
      <Dialog open={dispDialogOpen} onOpenChange={setDispDialogOpen}>
        <DialogContent className="bg-[#141414] border-white/10 max-w-sm">
          <DialogHeader>
            <DialogTitle className="text-[#D4AF37]">
              {dispEditId ? 'Modifier le tarif' : 'Ajouter un tarif'} — {getCategoryDisplayName(dispDialogCategory)}
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <div>
              <Label className="text-[#A1A1AA]">Durée (heures)</Label>
              <Select value={String(dispForm.duration_hours)} onValueChange={(v) => setDispForm({ ...dispForm, duration_hours: v })}>
                <SelectTrigger className="bg-[#1E1E1E] border-white/10 mt-1">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1E1E1E] border-white/10">
                  {DISPOSITION_DURATIONS.map((d) => (
                    <SelectItem key={d} value={String(d)}>{d}h</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label className="text-[#A1A1AA]">Montant horaire (€ / h)</Label>
              <Input
                type="number"
                min="0"
                step="0.01"
                value={dispForm.price}
                onChange={(e) => setDispForm({ ...dispForm, price: e.target.value })}
                className="bg-[#1E1E1E] border-white/10 mt-1"
                placeholder="Ex: 35.00"
              />
            </div>
            <Button
              onClick={handleDispSubmit}
              disabled={dispSubmitting || !dispForm.price}
              className="w-full bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]"
            >
              {dispSubmitting ? 'Enregistrement...' : dispEditId ? 'Modifier' : 'Ajouter'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
};

export default AdminPricing;
