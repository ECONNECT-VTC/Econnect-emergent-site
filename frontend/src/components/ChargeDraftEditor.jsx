import { useEffect, useState } from 'react';
import axios from 'axios';
import API_URL from '@/config';
import { parseApiError } from '@/utils/apiErrors';
import SupplementaryInvoices from './SupplementaryInvoices';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';

const blankLine = () => ({
  description: '', quantity: '1', unit_price_ttc: '', tax_treatment: 'vat', vat_percent: '', tax_reason: '',
});
const inputClass = 'w-full rounded border border-white/20 bg-[#1E1E1E] p-2 text-white';

export default function ChargeDraftEditor({ bookingId }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(null);
  const [lines, setLines] = useState([]);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [billingBusy, setBillingBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const url = `${API_URL}/api/admin/bookings/${encodeURIComponent(bookingId)}/charge-draft`;
  const locked = busy || billingBusy;

  useEffect(() => {
    const warn = (event) => {
      if (dirty) { event.preventDefault(); event.returnValue = ''; }
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  const load = async () => {
    if (dirty && !window.confirm('Les modifications non enregistrées seront perdues. Continuer ?')) return;
    setOpen(true);
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const { data } = await axios.get(url, { withCredentials: true, timeout: 15000 });
      if (!Number.isInteger(data?.revision) || !Array.isArray(data?.lines)) throw new Error('Brouillon de frais invalide.');
      setDraft(data);
      setLines(data.lines.map((line) => ({ ...line, vat_percent: line.vat_percent ?? '', tax_reason: line.tax_reason ?? '' })));
      setDirty(false);
    } catch (err) {
      setError(parseApiError(err, 'Impossible de charger le brouillon de frais.'));
    } finally { setBusy(false); }
  };
  const change = (index, patch) => {
    setLines((current) => current.map((line, position) => position === index ? { ...line, ...patch } : line));
    setDirty(true);
    setNotice('');
  };
  const save = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const payload = {
        revision: draft.revision,
        lines: lines.map((line) => ({
          ...line,
          vat_percent: line.tax_treatment === 'vat' ? line.vat_percent : null,
          tax_reason: line.tax_reason.trim() || null,
        })),
      };
      const { data } = await axios.put(url, payload, { withCredentials: true, timeout: 15000 });
      if (!Number.isInteger(data?.revision) || !Array.isArray(data?.lines)) throw new Error('Réponse de sauvegarde invalide.');
      setDraft(data);
      setLines(data.lines.map((line) => ({ ...line, vat_percent: line.vat_percent ?? '', tax_reason: line.tax_reason ?? '' })));
      setDirty(false);
      setNotice('Brouillon enregistré : aucun frais facturé ni paiement demandé.');
    } catch (err) {
      setError(parseApiError(err, 'Impossible d’enregistrer le brouillon de frais.'));
    } finally { setBusy(false); }
  };
  const close = () => {
    if (dirty && !window.confirm('Fermer supprimera les modifications non enregistrées. Continuer ?')) return;
    setOpen(false);
    setDraft(null);
    setDirty(false);
    setError('');
  };
  const requestClose = (nextOpen) => {
    if (nextOpen) { setOpen(true); return; }
    close();
  };

  return <>
    <button type="button" onClick={load} className="mt-4 rounded border border-[#D4AF37] px-3 py-1 text-sm text-[#D4AF37]">Préparer des frais</button>
    <Dialog open={open} onOpenChange={requestClose}>
      <DialogContent className="max-w-[96vw] bg-[#141414] text-white border-white/10 sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle className="text-[#D4AF37]">Brouillon de frais</DialogTitle>
        </DialogHeader>
        <div className="space-y-3" aria-label="Brouillon de frais">
          <p className="text-sm text-amber-200">Préparation uniquement : ces lignes ne sont pas encore facturées, n’affectent pas le solde et ne sont pas envoyées au client.</p>
          {error && <p role="alert" className="text-red-300">{error}</p>}
          {notice && <p role="status" className="text-green-300">{notice}</p>}
          {busy && <p role="status">Chargement…</p>}
          {!busy && !draft && <button type="button" onClick={load}>Réessayer</button>}
          {draft && <form onSubmit={save} className="space-y-4">
            <div className="overflow-x-auto rounded border border-white/10">
              <table className="w-full min-w-[900px] text-left text-sm">
                <thead className="bg-[#1E1E1E] text-[#C7B588]">
                  <tr>
                    <th className="p-2">Libellé</th>
                    <th className="w-24 p-2">Quantité</th>
                    <th className="w-36 p-2">Prix unitaire TTC (€)</th>
                    <th className="w-40 p-2">Traitement de TVA</th>
                    <th className="w-28 p-2">TVA (%)</th>
                    <th className="w-56 p-2">Motif de TVA</th>
                    <th className="w-28 p-2 text-right">Action</th>
                  </tr>
                </thead>
                <tbody>
                  {lines.map((line, index) => <tr key={index} className="border-t border-white/10 align-top">
                    <td className="p-2">
                      <label className="sr-only" htmlFor={`fee-${index}-description`}>Libellé</label>
                      <input id={`fee-${index}-description`} required maxLength={160} className={inputClass} value={line.description}
                        onChange={(event) => change(index, { description: event.target.value })} disabled={locked} />
                    </td>
                    <td className="p-2">
                      <label className="sr-only" htmlFor={`fee-${index}-quantity`}>Quantité</label>
                      <input id={`fee-${index}-quantity`} required type="number" min="0.001" max="100000" step="0.001" className={inputClass}
                        value={line.quantity} onChange={(event) => change(index, { quantity: event.target.value })} disabled={locked} />
                    </td>
                    <td className="p-2">
                      <label className="sr-only" htmlFor={`fee-${index}-price`}>Prix unitaire TTC</label>
                      <input id={`fee-${index}-price`} required type="number" min="0.01" max="1000000" step="0.01" className={inputClass}
                        value={line.unit_price_ttc} onChange={(event) => change(index, { unit_price_ttc: event.target.value })} disabled={locked} />
                    </td>
                    <td className="p-2">
                      <label className="sr-only" htmlFor={`fee-${index}-tax-treatment`}>Traitement de TVA</label>
                      <select id={`fee-${index}-tax-treatment`} className={inputClass} value={line.tax_treatment} disabled={locked}
                        onChange={(event) => change(index, { tax_treatment: event.target.value, vat_percent: '' })}>
                        <option value="vat">TVA applicable</option>
                        <option value="exempt">Exonéré</option>
                        <option value="outside_scope">Hors champ TVA</option>
                      </select>
                    </td>
                    <td className="p-2">
                      <label className="sr-only" htmlFor={`fee-${index}-vat`}>Taux de TVA</label>
                      <input id={`fee-${index}-vat`} type="number" min="0" max="100" step="0.01" className={inputClass}
                        required={line.tax_treatment === 'vat'} disabled={locked || line.tax_treatment !== 'vat'}
                        value={line.vat_percent} onChange={(event) => change(index, { vat_percent: event.target.value })} />
                    </td>
                    <td className="p-2">
                      <label className="sr-only" htmlFor={`fee-${index}-tax-reason`}>Motif de TVA</label>
                      <input id={`fee-${index}-tax-reason`} maxLength={300}
                        required={line.tax_treatment !== 'vat' || (line.vat_percent !== '' && Number(line.vat_percent) === 0)}
                        className={inputClass} value={line.tax_reason}
                        onChange={(event) => change(index, { tax_reason: event.target.value })} disabled={locked} />
                    </td>
                    <td className="p-2 text-right">
                      <button type="button" disabled={locked} className="text-red-300" onClick={() => {
                        setLines(lines.filter((_, position) => position !== index)); setDirty(true);
                      }}>Supprimer</button>
                    </td>
                  </tr>)}
                </tbody>
              </table>
            </div>
            <div className="flex flex-wrap gap-3 text-sm">
              <button type="button" disabled={locked || lines.length >= 40} onClick={() => { setLines([...lines, blankLine()]); setDirty(true); }}>Ajouter un frais</button>
              <button type="submit" disabled={locked || !dirty}>Enregistrer le brouillon</button>
              <button type="button" disabled={locked} onClick={load}>Recharger</button>
              <button type="button" disabled={locked} onClick={close}>Fermer</button>
            </div>
          </form>}
          {draft && <SupplementaryInvoices bookingId={bookingId} revision={draft.revision}
            hasLines={draft.lines.length > 0} dirty={dirty} onChanged={load} onBusyChange={setBillingBusy} />}
          {!draft && !busy && <button type="button" onClick={close}>Fermer</button>}
        </div>
      </DialogContent>
    </Dialog>
  </>;
}
